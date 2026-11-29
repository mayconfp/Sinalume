"""Normalização das sequências de landmarks. Precisa ser reproduzida igual no navegador (etapa 4).

Passos (VERSAO_NORMALIZACAO = 3):
1. Coordenadas x, y da imagem viram proporcionais: x é multiplicado por largura/altura, para que
   uma distância na horizontal e na vertical valha o mesmo.
2. Limpeza das mãos (`limpar`), na sequência inteira:
   a. Mão pela geometria: a marcação esquerda/direita do MediaPipe Hands se troca com frequência.
      Em cada quadro com os dois pulsos do corpo, cada mão vai para o lado do pulso do corpo mais
      perto do pulso dela (com as duas mãos, vale a atribuição de menor distância total). Sem os
      pulsos do corpo, fica a marcação do MediaPipe.
   b. Mão em repouso conta como ausente: nos quadros em que o pulso da mão está mais de
      LIMITE_ALTURA larguras de ombro abaixo do meio dos ombros E a velocidade dele está abaixo de
      LIMITE_VELOCIDADE (larguras de ombro por segundo). A velocidade de um quadro é a mediana das
      velocidades entre quadros vizinhos numa janela de JANELA quadros centrada nele; o tempo vem dos
      timestamps, então a regra vale igual em qualquer taxa de quadros. Sem ombros, não há filtro.
3. Recorte no tempo: do primeiro ao último quadro com alguma mão, com MARGEM quadros de folga. Sem
   mão nenhuma, a sequência inteira.
4. Origem no ponto médio dos ombros e escala pela largura dos ombros (mediana dos quadros com os
   dois ombros), para não depender da distância da câmera nem da posição na tela.
5. Reamostragem linear para N_QUADROS quadros.
6. Por quadro: x, y dos 49 pontos (98 valores; parte ausente = 0) e 3 indicadores de presença
   (corpo, mão esquerda, mão direita) = 101 atributos. A profundidade z fica de fora: no MediaPipe
   ela tem escalas diferentes para mãos e corpo e é a coordenada menos estável.
7. Opcional (`extra`, extrator v2 com --rosto): atributos por quadro acrescentados no fim, com o mesmo
   recorte no tempo e a mesma reamostragem (NaN = 0). O rosto são os 52 blendshapes e o indicador de
   rosto detectado: 101 + 53 = 154 atributos.
"""

import warnings
from dataclasses import dataclass

import numpy as np

from treino.landmarks import (
    BLENDSHAPES,
    MAO_DIR,
    MAO_ESQ,
    N_ANGULOS,
    N_BLENDSHAPES,
    N_PONTOS,
    OMBRO_DIR,
    OMBRO_ESQ,
    POSE,
    PULSO_DIR,
    PULSO_ESQ,
)

VERSAO_NORMALIZACAO = 3
N_QUADROS = 32
MARGEM = 2
N_ATRIBUTOS = N_PONTOS * 2 + 3
PARTES = (POSE, MAO_ESQ, MAO_DIR)
MAOS = (MAO_ESQ, MAO_DIR)
FPS_PADRAO = 30
"""Só quando não há timestamps (testes); o treino e o navegador sempre passam o tempo."""

# Limites escolhidos por `python -m treino.limites`, só com os sinalizadores do treino e sem olhar a
# acurácia. A tabela da escolha está em docs/machine-learning.md.
LIMITE_ALTURA = 1.45
"""Larguras de ombro abaixo do meio dos ombros (y cresce para baixo)."""
LIMITE_VELOCIDADE = 0.24
"""Larguras de ombro por segundo."""
JANELA = 5
"""Quadros na janela da mediana da velocidade (ímpar)."""


class SequenciaVazia(ValueError):
    pass


def presenca(pontos: np.ndarray) -> np.ndarray:
    """(T, 3) bool: corpo, mão esquerda e mão direita detectados em cada quadro."""
    return np.stack([~np.isnan(pontos[:, p, 0]).any(axis=1) for p in PARTES], axis=1)


def segundos(n: int, tempo_ms: np.ndarray | None) -> np.ndarray:
    if tempo_ms is None:
        return np.arange(n, dtype=np.float64) / FPS_PADRAO
    t = np.asarray(tempo_ms, dtype=np.float64) / 1000
    if t.shape != (n,) or (n > 1 and not (np.diff(t) > 0).all()):
        raise SequenciaVazia("tempo_ms precisa ter um valor por quadro, estritamente crescente")
    return t


def _proporcional(pontos: np.ndarray, largura: int, altura: int) -> np.ndarray:
    xy = pontos[:, :, :2].astype(np.float64).copy()
    xy[:, :, 0] *= largura / altura
    return xy


def _ombros(xy: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Centro e largura dos ombros (medianas dos quadros com os dois), ou None sem ombros."""
    ombros = xy[:, [OMBRO_ESQ, OMBRO_DIR], :]
    ok = ~np.isnan(ombros).any(axis=(1, 2))
    if not ok.any():
        return None
    centro = np.median(ombros[ok].mean(axis=1), axis=0)
    escala = float(np.median(np.linalg.norm(ombros[ok, 0] - ombros[ok, 1], axis=1)))
    if not np.isfinite(escala) or escala < 1e-3:
        return None
    return centro, escala


def _trocar_maos(xy: np.ndarray) -> np.ndarray:
    """Quadros em que as mãos do MediaPipe estão do lado errado do corpo (bool, T)."""
    pe, pd = xy[:, PULSO_ESQ], xy[:, PULSO_DIR]
    he, hd = xy[:, MAO_ESQ.start], xy[:, MAO_DIR.start]
    corpo = ~np.isnan(pe).any(1) & ~np.isnan(pd).any(1)
    tem_e, tem_d = ~np.isnan(he).any(1), ~np.isnan(hd).any(1)

    def dist(a, b):
        return np.linalg.norm(np.nan_to_num(a - b, nan=np.inf), axis=1)

    ambas = corpo & tem_e & tem_d
    troca_ambas = ambas & (dist(he, pd) + dist(hd, pe) < dist(he, pe) + dist(hd, pd))
    so_e = corpo & tem_e & ~tem_d & (dist(he, pd) < dist(he, pe))
    so_d = corpo & tem_d & ~tem_e & (dist(hd, pe) < dist(hd, pd))
    return troca_ambas | so_e | so_d


def velocidade(pulso: np.ndarray, t: np.ndarray, janela: int = JANELA) -> np.ndarray:
    """(T, 2) posições e (T,) segundos → (T,) velocidade por quadro. A velocidade de um quadro é a
    distância até o quadro anterior dividida pelo tempo; o valor final é a mediana dessas velocidades
    nos `janela` quadros centrados nele (um salto isolado ocupa só 2 dos 5 valores). NaN quando não há
    nenhuma velocidade na janela."""
    n = len(pulso)
    meia = janela // 2
    por_quadro = np.full(n, np.nan)
    if n > 1:
        por_quadro[1:] = np.linalg.norm(np.diff(pulso, axis=0), axis=1) / np.diff(t)
    preenchido = np.concatenate([np.full(meia, np.nan), por_quadro, np.full(meia, np.nan)])
    janelas = np.lib.stride_tricks.sliding_window_view(preenchido, 2 * meia + 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # janela só com NaN
        return np.nanmedian(janelas, axis=1)


@dataclass
class Analise:
    pontos: np.ndarray
    """Pontos com as mãos atribuídas pela geometria (antes do filtro de repouso)."""
    xy: np.ndarray
    """Os mesmos pontos em coordenadas proporcionais (T, 49, 2)."""
    ombros: tuple[np.ndarray, float] | None
    altura: np.ndarray
    """(T, 2): altura do pulso de cada mão, em larguras de ombro abaixo dos ombros (NaN = ausente)."""
    vel: np.ndarray
    """(T, 2): velocidade do pulso de cada mão, em larguras de ombro por segundo."""
    repouso: np.ndarray
    """(T, 2) bool: quadros em que cada mão está em repouso."""

    def coordenadas(self) -> np.ndarray | None:
        """(T, 49, 2) nas unidades da normalização (origem e escala pelos ombros), ou None."""
        if self.ombros is None:
            return None
        centro, escala = self.ombros
        return (self.xy - centro) / escala


def analisar(pontos: np.ndarray, largura: int, altura: int, tempo_ms: np.ndarray | None = None) -> Analise:
    t = segundos(len(pontos), tempo_ms)
    trocado = pontos.copy()
    troca = _trocar_maos(_proporcional(pontos, largura, altura))
    trocado[troca, MAO_ESQ], trocado[troca, MAO_DIR] = pontos[troca, MAO_DIR], pontos[troca, MAO_ESQ]
    xy = _proporcional(trocado, largura, altura)
    ref = _ombros(xy)
    n = len(pontos)
    alt = np.full((n, 2), np.nan)
    vel = np.full((n, 2), np.nan)
    if ref is not None:
        centro, escala = ref
        for i, mao in enumerate(MAOS):
            pulso = (xy[:, mao.start] - centro) / escala
            alt[:, i] = pulso[:, 1]
            vel[:, i] = velocidade(pulso, t)
    repouso = (alt > LIMITE_ALTURA) & (vel < LIMITE_VELOCIDADE)  # NaN compara como falso
    return Analise(trocado, xy, ref, alt, vel, repouso)


def limpar(pontos: np.ndarray, largura: int, altura: int, tempo_ms: np.ndarray | None = None) -> np.ndarray:
    """Cópia com as mãos atribuídas pela geometria e as mãos em repouso como ausentes (NaN)."""
    a = analisar(pontos, largura, altura, tempo_ms)
    out = a.pontos.copy()
    for i, mao in enumerate(MAOS):
        out[a.repouso[:, i], mao] = np.nan
    return out


def trecho_com_maos(pontos: np.ndarray, margem: int = MARGEM) -> slice:
    maos = presenca(pontos)[:, 1:].any(axis=1)
    idx = np.flatnonzero(maos)
    if idx.size == 0:
        return slice(0, len(pontos))
    return slice(max(0, idx[0] - margem), min(len(pontos), idx[-1] + 1 + margem))


def reamostrar(x: np.ndarray, n: int) -> np.ndarray:
    """Interpolação linear ao longo do eixo 0 para `n` quadros."""
    t = len(x)
    if t == 1:
        return np.repeat(x, n, axis=0)
    pos = np.linspace(0, t - 1, n)
    lo = np.floor(pos).astype(int)
    hi = np.minimum(lo + 1, t - 1)
    w = (pos - lo).reshape(-1, *([1] * (x.ndim - 1)))
    return x[lo] * (1 - w) + x[hi] * w


def normalizar(
    pontos: np.ndarray,
    largura: int,
    altura: int,
    tempo_ms: np.ndarray | None = None,
    recortar: bool = True,
    extra: np.ndarray | None = None,
) -> np.ndarray:
    """(T, 49, 3) com NaN → (N_QUADROS, N_ATRIBUTOS + k) float32, com `extra` (T, k) opcional."""
    if pontos.ndim != 3 or pontos.shape[1:] != (N_PONTOS, 3) or len(pontos) == 0:
        raise SequenciaVazia(f"formato inesperado: {pontos.shape}")
    if extra is not None and (np.ndim(extra) != 2 or len(extra) != len(pontos)):
        raise SequenciaVazia(f"atributos extras sem um valor por quadro: {np.shape(extra)}")
    pontos = limpar(pontos, largura, altura, tempo_ms)
    fatia = trecho_com_maos(pontos) if recortar else slice(None)
    pontos = pontos[fatia]
    xy = _proporcional(pontos, largura, altura)

    ref = _ombros(xy)
    if ref is not None:
        centro, escala = ref
    else:  # sem ombros: centro das mãos visíveis, ou da imagem inteira
        visiveis = xy[~np.isnan(xy[:, :, 0])]
        centro = visiveis.mean(axis=0) if len(visiveis) else np.array([0.5 * largura / altura, 0.5])
        escala = 0.25  # largura típica dos ombros em proporção da altura da imagem
    xy = (xy - centro) / escala

    pres = presenca(pontos).astype(np.float64)
    xy = np.nan_to_num(xy, nan=0.0)
    partes = [xy.reshape(len(xy), -1), pres]
    if extra is not None:
        partes.append(np.nan_to_num(np.asarray(extra, dtype=np.float64)[fatia], nan=0.0))
    quadros = np.concatenate(partes, axis=1)
    return reamostrar(quadros, N_QUADROS).astype(np.float32)


# --- Rosto v2 (docs/machine-learning.md) ---------------------------------------------------------------------

VERSAO_ROSTO = 2
GRUPOS_ROSTO = ("brow", "cheek", "jaw", "mouth")
"""Sobrancelha, bochecha, mandíbula e boca. Ficam de fora `_neutral`, os olhos (`eye*`) e o nariz."""
BLENDSHAPES_ROSTO = tuple(i for i, n in enumerate(BLENDSHAPES) if n.startswith(GRUPOS_ROSTO))
"""Índices dos 35 blendshapes usados, na ordem do modelo."""
N_ATRIBUTOS_ROSTO_V2 = 2 * len(BLENDSHAPES_ROSTO) + 2 * N_ANGULOS + 1  # 77


def _relativo(v: np.ndarray, ok: np.ndarray) -> np.ndarray:
    """Cada coluna menos a mediana dos quadros com rosto do próprio vídeo; NaN nos quadros sem rosto."""
    out = np.full(v.shape, np.nan)
    if ok.any():
        out[ok] = v[ok] - np.median(v[ok], axis=0)
    return out


def _derivada(v: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Diferença para o quadro anterior dividida pelo tempo (por segundo). 0 no primeiro quadro e onde
    um dos dois quadros não tem rosto."""
    out = np.zeros(v.shape)
    if len(v) > 1:
        d = np.diff(v, axis=0) / np.diff(t)[:, None]
        out[1:] = np.nan_to_num(d, nan=0.0)
    return out


def atributos_rosto(rosto: np.ndarray, cabeca: np.ndarray, tempo_ms: np.ndarray | None = None) -> np.ndarray:
    """(T, 52) blendshapes e (T, 3) ângulos da cabeça, NaN sem rosto → (T, 77):
    35 blendshapes relativos, as derivadas deles, 3 ângulos relativos, as derivadas deles e o indicador
    de rosto detectado. "Relativo" é menos a mediana do próprio vídeo: sai o rosto parado da pessoa e
    fica o movimento. Quadros sem rosto ficam NaN (viram 0 na normalização), com o indicador 0."""
    n = len(rosto)
    if rosto.shape != (n, N_BLENDSHAPES) or cabeca.shape != (n, N_ANGULOS):
        raise SequenciaVazia(f"rosto em formato inesperado: {rosto.shape}, {cabeca.shape}")
    t = segundos(n, tempo_ms)
    bs = rosto[:, BLENDSHAPES_ROSTO].astype(np.float64)
    ang = cabeca.astype(np.float64)
    ok = ~np.isnan(rosto).any(axis=1) & ~np.isnan(cabeca).any(axis=1)
    rel_bs, rel_ang = _relativo(bs, ok), _relativo(ang, ok)
    return np.concatenate(
        [rel_bs, _derivada(rel_bs, t), rel_ang, _derivada(rel_ang, t), ok[:, None].astype(np.float64)], axis=1
    )


def trechos_sem_maos(
    pontos: np.ndarray, largura: int, altura: int, tempo_ms: np.ndarray | None = None, minimo: int = 12
) -> list[slice]:
    """Trechos longos sem mão (fora do quadro ou em repouso) no início e no fim do vídeo. Viram
    exemplos de "nenhum sinal" do mesmo ambiente dos sinais."""
    maos = presenca(limpar(pontos, largura, altura, tempo_ms))[:, 1:].any(axis=1)
    idx = np.flatnonzero(maos)
    if idx.size == 0:
        return [slice(0, len(pontos))] if len(pontos) >= minimo else []
    out = []
    if idx[0] - MARGEM >= minimo:
        out.append(slice(0, idx[0] - MARGEM))
    if len(pontos) - (idx[-1] + 1 + MARGEM) >= minimo:
        out.append(slice(idx[-1] + 1 + MARGEM, len(pontos)))
    return out
