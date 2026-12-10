"""Normalização de uma mão (21 pontos do MediaPipe) para o classificador do alfabeto manual.

A mesma função vale para as fotos, os CSVs de pontos prontos e a câmera ao vivo. No navegador ela é
reproduzida igual, com fixtures de paridade, como em normalizar.py.

Passos (VERSAO_MAO = 1):
1. x e z multiplicados pela proporção da imagem (largura/altura). No MediaPipe, x e z vêm em frações da
   largura e y em frações da altura; assim, uma distância vale o mesmo em qualquer direção.
2. Origem no pulso (ponto 0).
3. Escala: a maior distância, em x e y, de um ponto ao pulso vira 1. A posição na tela e a distância da
   câmera deixam de importar. A escala usa só x e y, porque o z é a coordenada menos estável.
4. Sem girar: a orientação da mão distingue letras (o H e o U têm a mesma forma, deitada ou em pé).
5. Sem escolher a mão: as letras não se distinguem por espelho. O treino aumenta com espelhamento, e a
   classificação faz a média da mão e do seu espelho, então o resultado é o mesmo com qualquer mão.

Saída: 63 números (x, y, z dos 21 pontos, o pulso em 0).
"""

import numpy as np

VERSAO_MAO = 1
N_MAO = 21
N_ATRIBUTOS_MAO = N_MAO * 3
PULSO = 0
ESCALA_MINIMA = 1e-6


class MaoInvalida(ValueError):
    pass


def normalizar_mao(pontos: np.ndarray, proporcao: float) -> np.ndarray:
    """(21, 3) na escala do MediaPipe → (63,) float32 normalizado."""
    p = np.asarray(pontos, dtype=np.float64)
    if p.shape != (N_MAO, 3) or not np.isfinite(p).all():
        raise MaoInvalida("esperados 21 pontos (x, y, z) finitos")
    if not (np.isfinite(proporcao) and 0.1 <= proporcao <= 10.0):
        raise MaoInvalida(f"proporção da imagem inválida: {proporcao!r}")
    p = p.copy()
    p[:, 0] *= proporcao
    p[:, 2] *= proporcao
    p -= p[PULSO]
    escala = float(np.max(np.hypot(p[:, 0], p[:, 1])))
    if escala < ESCALA_MINIMA:
        raise MaoInvalida("mão sem tamanho (pontos coincidentes)")
    return (p / escala).astype(np.float32).ravel()


def espelhar(v: np.ndarray) -> np.ndarray:
    """O espelho de vetores normalizados (..., 63): com o pulso na origem, é só trocar o sinal de x."""
    e = np.array(v, dtype=np.float32, copy=True)
    e[..., 0::3] *= -1
    return e


def _reescalar(p: np.ndarray) -> np.ndarray:
    """(N, 21, 3) com o pulso na origem → maior distância em x e y igual a 1 em cada amostra."""
    escala = np.max(np.hypot(p[..., 0], p[..., 1]), axis=1)
    return p / np.maximum(escala, ESCALA_MINIMA)[:, None, None]


def aumentar(
    v: np.ndarray,
    rng: np.random.Generator,
    graus: float = 15.0,
    esticar: float = 0.3,
    ruido: float = 0.01,
) -> np.ndarray:
    """Variações para o treino, a partir de vetores normalizados (N, 63):
    - espelho em metade das amostras;
    - giro em x/y de até ±`graus`;
    - x esticado ou encolhido por e^U(-esticar, esticar), para cobrir as fotos esticadas pelo Roboflow e a
      proporção desconhecida das fontes de pontos prontos;
    - ruído gaussiano.
    Depois a escala volta a 1 e o pulso fica na origem."""
    n = len(v)
    p = np.array(v, dtype=np.float64).reshape(n, N_MAO, 3)
    espelho = rng.random(n) < 0.5
    p[espelho, :, 0] *= -1
    p[:, :, 0] *= np.exp(rng.uniform(-esticar, esticar, n))[:, None]
    ang = np.deg2rad(rng.uniform(-graus, graus, n))
    c, s = np.cos(ang)[:, None], np.sin(ang)[:, None]
    x, y = p[:, :, 0].copy(), p[:, :, 1].copy()
    p[:, :, 0], p[:, :, 1] = c * x - s * y, s * x + c * y
    p += rng.normal(0.0, ruido, p.shape)
    p -= p[:, PULSO : PULSO + 1]
    return _reescalar(p).astype(np.float32).reshape(n, N_ATRIBUTOS_MAO)
