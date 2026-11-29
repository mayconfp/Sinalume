"""Aumento de dados com a mão parada (treino v3).

Cada exemplo de treino ganha uma cópia que, com probabilidade de metade para cada caso:
- ganha uma mão parada embaixo, no lado de uma mão ausente, nos quadros em que ela está ausente; ou
- perde a mão que ficou quase parada o clipe inteiro, abaixo da altura da mão de apoio.

Se o caso sorteado não se aplica ao exemplo, vale o outro; se nenhum se aplica, a cópia fica igual. O
formato da mão vem de mãos em repouso reais (moldes) dos exemplos de treino da rodada, nunca da
validação nem do teste. Validação e teste nunca são aumentados.

O aumento trabalha sobre as sequências já normalizadas (N_QUADROS × N_ATRIBUTOS): cobre o caso em que o
filtro de repouso da normalização erra.
"""

from dataclasses import dataclass

import numpy as np

from treino.landmarks import MAO_DIR, MAO_ESQ, N_PONTOS
from treino.normalizar import LIMITE_VELOCIDADE, N_ATRIBUTOS, Analise

MAOS = (MAO_ESQ, MAO_DIR)
ALTURA_APOIO = 1.0
"""Larguras de ombro abaixo dos ombros. Acima disso, uma mão parada pode ser a mão de apoio de um
sinal com as duas mãos, e nunca é tirada."""
ALTURA_MIN, ALTURA_MAX = 1.0, 1.9
"""Faixa sorteada para a altura do pulso da mão acrescentada (a vista nos dados)."""
FRACAO_PARADA = 0.9
"""Mão "quase parada o clipe inteiro": velocidade abaixo do limite em pelo menos 90% dos quadros."""
TREMOR_P95 = 0.11
"""Percentil 95 do tremor das mãos que descansam, em larguras de ombro (python -m treino.limites).
A amplitude de cada cópia é sorteada entre 0 e 2 vezes esse valor."""
MIN_QUADROS = 3
PRESENCA = N_PONTOS * 2  # índice do primeiro indicador de presença (corpo)


@dataclass(frozen=True)
class Molde:
    lado: int
    """0 = mão esquerda, 1 = mão direita."""
    pulso: tuple[float, float]
    forma: np.ndarray
    """(21, 2): cada ponto da mão menos o pulso, nas unidades da normalização."""

    def espelhado(self) -> "Molde":
        forma = self.forma.copy()
        forma[:, 0] *= -1
        return Molde(1 - self.lado, (-self.pulso[0], self.pulso[1]), forma)


def moldes_do_video(a: Analise) -> list[Molde]:
    """Mãos que a normalização tirou por estarem em repouso, como moldes para o aumento."""
    coords = a.coordenadas()
    if coords is None:
        return []
    out = []
    for i, mao in enumerate(MAOS):
        m = a.repouso[:, i]
        if m.sum() < MIN_QUADROS:
            continue
        pontos = coords[m, mao]  # (k, 21, 2)
        forma = np.median(pontos - pontos[:, :1], axis=0)
        pulso = np.median(pontos[:, 0], axis=0)
        out.append(Molde(i, (float(pulso[0]), float(pulso[1])), forma.astype(np.float32)))
    return out


def maos_paradas(a: Analise) -> tuple[bool, bool]:
    """Cada mão que sobrou depois do filtro ficou quase parada o clipe inteiro, abaixo da mão de apoio?"""
    out = []
    for i in (0, 1):
        tem = ~np.isnan(a.altura[:, i]) & ~a.repouso[:, i]
        if tem.sum() < MIN_QUADROS:
            out.append(False)
            continue
        parada = np.mean(a.vel[tem, i] < LIMITE_VELOCIDADE) >= FRACAO_PARADA  # NaN conta como mexendo
        out.append(bool(parada and np.median(a.altura[tem, i]) > ALTURA_APOIO))
    return out[0], out[1]


def _acrescentar(c: np.ndarray, lado: int, moldes: list[Molde], rng, tremor_p95: float) -> None:
    xy = c[:, :PRESENCA].reshape(len(c), N_PONTOS, 2)
    ausente = c[:, PRESENCA + 1 + lado] < 0.5
    do_lado = [m for m in moldes if m.lado == lado] or [m.espelhado() for m in moldes]
    m = do_lado[rng.integers(len(do_lado))]
    pulso = np.array([m.pulso[0], rng.uniform(ALTURA_MIN, ALTURA_MAX)])
    amplitude = rng.uniform(0, 2 * tremor_p95)
    tremor = rng.normal(0, amplitude / np.sqrt(2), (int(ausente.sum()), 1, 2))
    xy[ausente, MAOS[lado]] = pulso + m.forma + tremor
    c[:, PRESENCA + 1 + lado][ausente] = 1.0


def _tirar(c: np.ndarray, lado: int) -> None:
    xy = c[:, :PRESENCA].reshape(len(c), N_PONTOS, 2)
    xy[:, MAOS[lado]] = 0.0
    c[:, PRESENCA + 1 + lado] = 0.0


def aumentar(
    x: np.ndarray,
    paradas: list[tuple[bool, bool]],
    moldes: list[Molde],
    seed: int = 0,
    tremor_p95: float = TREMOR_P95,
) -> np.ndarray:
    """(N, N_QUADROS, N_ATRIBUTOS) → uma cópia aumentada de cada exemplo, na mesma ordem."""
    if x.ndim != 3 or x.shape[2] < N_ATRIBUTOS or len(paradas) != len(x):  # com rosto: mais atributos no fim
        raise ValueError("formato inesperado no aumento")
    rng = np.random.default_rng(seed)
    out = x.copy()
    for i, c in enumerate(out):
        pode_acrescentar = [j for j in (0, 1) if moldes and (c[:, PRESENCA + 1 + j] < 0.5).any()]
        pode_tirar = [j for j in (0, 1) if paradas[i][j] and (c[:, PRESENCA + 1 + j] >= 0.5).any()]
        acrescentar = rng.random() < 0.5
        if acrescentar and not pode_acrescentar:
            acrescentar = False
        elif not acrescentar and not pode_tirar:
            acrescentar = bool(pode_acrescentar)
        if acrescentar:
            _acrescentar(c, pode_acrescentar[rng.integers(len(pode_acrescentar))], moldes, rng, tremor_p95)
        elif pode_tirar:
            _tirar(c, pode_tirar[rng.integers(len(pode_tirar))])
    return out


def com_aumento(x, y, paradas, moldes, seed: int = 0):
    """Os exemplos originais seguidos das cópias aumentadas (x e y concatenados)."""
    return np.concatenate([x, aumentar(x, paradas, moldes, seed)]), np.concatenate([y, y])
