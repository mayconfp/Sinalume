"""Normalização das sequências de landmarks. Precisa ser reproduzida igual no navegador (etapa 4).

Passos (VERSAO_NORMALIZACAO = 1):
1. Coordenadas x, y da imagem viram proporcionais: x é multiplicado por largura/altura, para que
   uma distância na horizontal e na vertical valha o mesmo.
2. Recorte no tempo: do primeiro ao último quadro com alguma mão detectada, com MARGEM quadros de
   folga. Sem mão nenhuma, a sequência inteira.
3. Origem no ponto médio dos ombros e escala pela largura dos ombros (mediana dos quadros com os
   dois ombros), para não depender da distância da câmera nem da posição na tela.
4. Reamostragem linear para N_QUADROS quadros.
5. Por quadro: x, y dos 49 pontos (98 valores; parte ausente = 0) e 3 indicadores de presença
   (corpo, mão esquerda, mão direita) = 101 atributos. A profundidade z fica de fora: no MediaPipe
   ela tem escalas diferentes para mãos e corpo e é a coordenada menos estável.
"""

import numpy as np

from treino.landmarks import MAO_DIR, MAO_ESQ, N_PONTOS, OMBRO_DIR, OMBRO_ESQ, POSE

VERSAO_NORMALIZACAO = 1
N_QUADROS = 32
MARGEM = 2
N_ATRIBUTOS = N_PONTOS * 2 + 3
PARTES = (POSE, MAO_ESQ, MAO_DIR)


class SequenciaVazia(ValueError):
    pass


def presenca(pontos: np.ndarray) -> np.ndarray:
    """(T, 3) bool: corpo, mão esquerda e mão direita detectados em cada quadro."""
    return np.stack([~np.isnan(pontos[:, p, 0]).any(axis=1) for p in PARTES], axis=1)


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


def normalizar(pontos: np.ndarray, largura: int, altura: int, recortar: bool = True) -> np.ndarray:
    """(T, 49, 3) com NaN → (N_QUADROS, N_ATRIBUTOS) float32."""
    if pontos.ndim != 3 or pontos.shape[1:] != (N_PONTOS, 3) or len(pontos) == 0:
        raise SequenciaVazia(f"formato inesperado: {pontos.shape}")
    if recortar:
        pontos = pontos[trecho_com_maos(pontos)]
    xy = pontos[:, :, :2].astype(np.float64).copy()
    xy[:, :, 0] *= largura / altura

    ombros = xy[:, [OMBRO_ESQ, OMBRO_DIR], :]
    ok = ~np.isnan(ombros).any(axis=(1, 2))
    if ok.any():
        centro = np.median(ombros[ok].mean(axis=1), axis=0)
        escala = np.median(np.linalg.norm(ombros[ok, 0] - ombros[ok, 1], axis=1))
    else:  # sem ombros: centro e escala das mãos visíveis, ou da imagem inteira
        visiveis = xy[~np.isnan(xy[:, :, 0])]
        centro = visiveis.mean(axis=0) if len(visiveis) else np.array([0.5 * largura / altura, 0.5])
        escala = 0.0
    if not np.isfinite(escala) or escala < 1e-3:
        escala = 0.25  # largura típica dos ombros em proporção da altura da imagem
    xy = (xy - centro) / escala

    pres = presenca(pontos).astype(np.float64)
    xy = np.nan_to_num(xy, nan=0.0)
    quadros = np.concatenate([xy.reshape(len(xy), -1), pres], axis=1)
    return reamostrar(quadros, N_QUADROS).astype(np.float32)


def trechos_sem_maos(pontos: np.ndarray, minimo: int = 12) -> list[slice]:
    """Trechos longos sem mão nenhuma no início e no fim do vídeo (pessoa em repouso). Viram
    exemplos de "nenhum sinal" do mesmo ambiente dos sinais."""
    maos = presenca(pontos)[:, 1:].any(axis=1)
    idx = np.flatnonzero(maos)
    if idx.size == 0:
        return [slice(0, len(pontos))] if len(pontos) >= minimo else []
    out = []
    if idx[0] - MARGEM >= minimo:
        out.append(slice(0, idx[0] - MARGEM))
    if len(pontos) - (idx[-1] + 1 + MARGEM) >= minimo:
        out.append(slice(idx[-1] + 1 + MARGEM, len(pontos)))
    return out
