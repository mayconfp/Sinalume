"""Protocolo do WebSocket /signs/ao-vivo (docs/balanceamento.md): só mensagens binárias.

Quadro (página → servidor): `SQF1`, o tempo do quadro em ms (float64 little-endian) e um JPEG de até
MAX_LADO px de lado e MAX_PIXELS pixels. A mensagem inteira tem até MAX_BYTES_QUADRO.
Resposta (servidor → página): `SPF1`, o mesmo tempo e N_VALORES float32 little-endian: x e y dos 49 pontos
de mãos e corpo, os 52 blendshapes, os 3 ângulos da cabeça e o tempo de cada modelo (NaN onde não houve
detecção). Nada da imagem volta, nem a malha do rosto, nem a matriz da cabeça.

O JPEG é conferido antes de decodificar: o mágico, os marcadores até o SOF (com teto de segmentos) e as
dimensões declaradas. Só então o OpenCV decodifica, e o resultado precisa ter as mesmas dimensões. Assim um
arquivo pequeno que declara uma imagem enorme (bomba de descompressão) nunca chega a ser decodificado.
"""

import math
import struct
from enum import IntEnum

import numpy as np

from src.module.signs.extrator import N_ANGULOS, N_BLENDSHAPES, N_PONTOS, Quadro

MAGICO_QUADRO = b"SQF1"
MAGICO_RESPOSTA = b"SPF1"
CABECALHO = struct.Struct("<4sd")
MAX_BYTES_QUADRO = 64 * 1024
"""Teto de uma mensagem (também o `ws_max_size` do uvicorn, em scripts/run_api.py)."""
MAX_LADO = 640
MIN_LADO = 16
MAX_PIXELS = 640 * 480
MAX_TEMPO_MS = 2.0**52
N_VALORES = N_PONTOS * 2 + N_BLENDSHAPES + N_ANGULOS + 3
TAMANHO_RESPOSTA = CABECALHO.size + N_VALORES * 4
MAX_SEGMENTOS = 64

# SOF baseline, estendido e progressivo (Huffman). Os outros (sem perdas, aritmético) são recusados.
_SOF_ACEITOS = frozenset({0xC0, 0xC1, 0xC2})
_SOF_RECUSADOS = frozenset({0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})


class Fechamento(IntEnum):
    """Códigos de fechamento (4000 a 4999 são da aplicação). A página decide o que fazer com cada um."""

    NORMAL = 1000
    GRANDE = 1009
    INTERNO = 1011
    INVALIDO = 4400
    SEM_SESSAO = 4401  # a página renova a sessão e tenta de novo
    OCIOSO = 4408
    JA_CONECTADO = 4409
    EXPIROU = 4410  # a sessão do WebSocket acabou (tempo máximo ou o token venceu): reconectar
    LIMITE = 4429
    INDISPONIVEL = 4503  # desligado, cheio ou fora: a página fica no aparelho


class QuadroInvalido(ValueError):
    pass


def dimensoes_jpeg(dados: bytes | memoryview) -> tuple[int, int]:
    """(largura, altura) declaradas no SOF, sem decodificar. Percorre só os cabeçalhos dos segmentos."""
    n = len(dados)
    if n < 4 or dados[0] != 0xFF or dados[1] != 0xD8 or dados[2] != 0xFF:
        raise QuadroInvalido("mágico")
    i = 2
    for _ in range(MAX_SEGMENTOS):
        if i + 4 > n or dados[i] != 0xFF:
            break
        marcador = dados[i + 1]
        if marcador == 0xFF:  # byte de preenchimento antes do marcador
            i += 1
            continue
        if marcador == 0x01 or 0xD0 <= marcador <= 0xD7:  # marcadores sem comprimento
            i += 2
            continue
        if marcador in (0xD8, 0xD9, 0xDA):  # outro SOI, fim ou dados da imagem antes do SOF
            break
        comprimento = (dados[i + 2] << 8) | dados[i + 3]
        if comprimento < 2 or i + 2 + comprimento > n:
            break
        if marcador in _SOF_ACEITOS:
            if comprimento < 8:
                break
            altura = (dados[i + 5] << 8) | dados[i + 6]
            largura = (dados[i + 7] << 8) | dados[i + 8]
            componentes = dados[i + 9]
            if componentes not in (1, 3):
                break
            return largura, altura
        if marcador in _SOF_RECUSADOS:
            break
        i += 2 + comprimento
    raise QuadroInvalido("jpeg")


def ler_cabecalho(dados: bytes) -> tuple[float, int, int]:
    """Confere a mensagem sem decodificar: (tempo em ms, largura, altura). Levanta QuadroInvalido."""
    if len(dados) > MAX_BYTES_QUADRO or len(dados) < CABECALHO.size + 4:
        raise QuadroInvalido("tamanho")
    magico, t_ms = CABECALHO.unpack_from(dados)
    if magico != MAGICO_QUADRO:
        raise QuadroInvalido("formato")
    if not math.isfinite(t_ms) or t_ms < 0 or t_ms > MAX_TEMPO_MS:
        raise QuadroInvalido("tempo")
    largura, altura = dimensoes_jpeg(memoryview(dados)[CABECALHO.size :])
    if not (MIN_LADO <= largura <= MAX_LADO and MIN_LADO <= altura <= MAX_LADO) or largura * altura > MAX_PIXELS:
        raise QuadroInvalido("dimensões")
    return t_ms, largura, altura


def decodificar(dados: bytes, largura: int, altura: int) -> np.ndarray:
    """JPEG já conferido por `ler_cabecalho` → RGB (altura, largura, 3) uint8 contíguo. Sem aplicar a
    orientação do EXIF: a imagem decodificada tem de ter exatamente as dimensões declaradas."""
    import cv2

    jpeg = np.frombuffer(dados, dtype=np.uint8, offset=CABECALHO.size)
    bgr = cv2.imdecode(jpeg, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if bgr is None or bgr.shape != (altura, largura, 3):
        raise QuadroInvalido("jpeg")
    return np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))


def codificar_resposta(t_ms: float, quadro: Quadro) -> bytes:
    valores = np.concatenate(
        [
            quadro.pontos[:, :2].reshape(-1),
            quadro.rosto,
            quadro.cabeca,
            np.asarray(quadro.tempos, dtype=np.float64),
        ]
    ).astype("<f4")
    if valores.size != N_VALORES:
        raise ValueError("resposta com tamanho inesperado")
    return CABECALHO.pack(MAGICO_RESPOSTA, t_ms) + valores.tobytes()


class Capacidade:
    """Sessões ao vivo abertas neste processo (o event loop é um só: sem lock)."""

    def __init__(self, maximo: int) -> None:
        self.maximo = maximo
        self.em_uso = 0

    def ocupar(self) -> bool:
        if self.em_uso >= self.maximo:
            return False
        self.em_uso += 1
        return True

    def liberar(self) -> None:
        self.em_uso = max(0, self.em_uso - 1)
