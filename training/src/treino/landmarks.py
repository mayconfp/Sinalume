"""Extração de landmarks com o MediaPipe Tasks: mãos (HandLandmarker), parte de cima do corpo
(PoseLandmarker) e expressão facial (FaceLandmarker, desde o extrator v2).

Extrator v3: o rosto vem de um recorte da cabeça feito pela pose do mesmo quadro (quadrado centrado
no nariz, com lado de RECORTE_ROSTO × a largura dos ombros), em modo IMAGE. No quadro inteiro, o
detector de rosto de curto alcance falhava em várias pessoas (ver docs/machine-learning.md).
O recorte existe só na memória.

Extrator v4 (docs/machine-learning.md): além dos blendshapes, os 3 ângulos da pose da cabeça (guinada,
arfagem e rolagem, em graus), tirados da matriz de transformação do FaceLandmarker. Da matriz, só a
rotação vira os 3 ângulos; a matriz e a translação nunca são guardadas.

Do rosto, só os 52 blendshapes (coeficientes de expressão entre 0 e 1), os 3 ângulos da cabeça e se o
rosto foi detectado. A malha de 478 pontos que o FaceLandmarker calcula fica só na memória e nunca é
lida nem guardada, e nenhuma imagem do rosto é salva.

O mesmo layout, os mesmos modelos (.task, conferidos por SHA-256) e a mesma normalização
(treino.normalizar) serão usados no navegador na etapa 4. Mudou qualquer um deles: suba
VERSAO_EXTRATOR e extraia de novo.
"""

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from treino.baixar import Item, fetch, sha256_check
from treino.config import CHECKSUMS

VERSAO_EXTRATOR = 4

RECORTE_ROSTO = 2.5
"""Lado do recorte da cabeça, em larguras de ombro (aprovado na fase 9, fixo antes da passada)."""
RECORTE_MIN_PX = 16
"""Recorte menor que isso (pessoa muito longe ou pose errada) fica sem rosto."""

# Menos ruído do MediaPipe/LiteRT no terminal (só erros).
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

# Pontos do PoseLandmarker usados: nariz, ombros, cotovelos e pulsos (a parte de baixo do corpo
# raramente aparece numa webcam).
POSE_IDX = (0, 11, 12, 13, 14, 15, 16)
N_MAO = 21
POSE = slice(0, len(POSE_IDX))
MAO_ESQ = slice(POSE.stop, POSE.stop + N_MAO)
MAO_DIR = slice(MAO_ESQ.stop, MAO_ESQ.stop + N_MAO)
N_PONTOS = MAO_DIR.stop  # 49
NARIZ = 0  # posição de 0 dentro de POSE_IDX
OMBRO_ESQ, OMBRO_DIR = 1, 2  # posições de 11 e 12 dentro de POSE_IDX
PULSO_ESQ, PULSO_DIR = 5, 6  # posições de 15 e 16 dentro de POSE_IDX

# Os 52 blendshapes do FaceLandmarker, na ordem do modelo (o índice de cada categoria). O nome de
# cada um é conferido a cada detecção: um modelo com outra ordem para a extração.
BLENDSHAPES = (
    "_neutral", "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft", "eyeBlinkRight", "eyeLookDownLeft",
    "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight", "eyeWideLeft", "eyeWideRight",
    "jawForward", "jawLeft", "jawOpen", "jawRight", "mouthClose", "mouthDimpleLeft", "mouthDimpleRight",
    "mouthFrownLeft", "mouthFrownRight", "mouthFunnel", "mouthLeft", "mouthLowerDownLeft",
    "mouthLowerDownRight", "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight",
    "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper", "mouthSmileLeft",
    "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight", "mouthUpperUpLeft", "mouthUpperUpRight",
    "noseSneerLeft", "noseSneerRight",
)  # fmt: skip
N_BLENDSHAPES = len(BLENDSHAPES)  # 52
ANGULOS_CABECA = ("guinada", "arfagem", "rolagem")
"""Graus: guinada (virar para os lados, eixo y), arfagem (acenar, eixo x) e rolagem (inclinar, eixo z)."""
N_ANGULOS = len(ANGULOS_CABECA)

# Altura máxima do quadro entregue ao MediaPipe (as coordenadas saem normalizadas; reduzir só
# acelera os vídeos 4K).
ALTURA_MAX = 720


@dataclass(frozen=True)
class Modelo:
    nome: str
    url: str
    sha256: str
    tamanho: int


def modelos() -> dict[str, Modelo]:
    out = {}
    for line in (CHECKSUMS / "mediapipe.sha256").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            digest, size, name, url = line.split("  ")
            out[name] = Modelo(name, url, digest, int(size))
    return out


def baixar_modelos(destino: Path) -> dict[str, Path]:
    paths = {}
    for m in modelos().values():
        dest = destino / m.nome
        fetch(Item(m.url, dest, m.tamanho, sha256_check(m.sha256)), log=lambda *_: None)
        paths[m.nome] = dest
    return paths


@dataclass
class Sequencia:
    pontos: np.ndarray  # (T, N_PONTOS, 3) float32, NaN onde a parte não foi detectada
    tempo_ms: np.ndarray  # (T,) int64, estritamente crescente
    largura: int
    altura: int
    rosto: np.ndarray | None = None  # (T, 52) float32, NaN onde o rosto não foi detectado (extrator v2)
    cabeca: np.ndarray | None = None  # (T, 3) float32 em graus, NaN sem rosto (extrator v4)


def quadros_do_video(path: Path) -> Iterator[tuple[np.ndarray, int]]:
    """Quadros RGB (já na orientação de exibição) e o tempo em ms, lidos com o PyAV."""
    import av

    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        for frame in container.decode(stream):
            yield preparar_quadro(frame), int(round(float(frame.time or 0) * 1000))


def preparar_quadro(frame) -> np.ndarray:
    """Reduz para no máximo ALTURA_MAX (na orientação de exibição) e aplica a rotação do vídeo."""
    rot = int(getattr(frame, "rotation", 0) or 0)
    w, h = frame.width, frame.height
    shown_h = w if rot % 180 else h
    scale = min(1.0, ALTURA_MAX / shown_h)
    w2, h2 = max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2)
    img = frame.reformat(width=w2, height=h2, format="rgb24").to_ndarray()
    if rot % 360:
        img = np.rot90(img, k=rot // 90)
    # O PyAV pode devolver as linhas com bytes de preenchimento (ex.: 360 px de largura → 1.104 bytes por
    # linha, em vez de 1.080). O mp.Image lê a memória como contígua e veria uma imagem embaralhada:
    # sem nenhuma detecção nos vídeos do Slovo (docs/machine-learning.md).
    return np.ascontiguousarray(img)


def recorte_cabeca(rgb: np.ndarray, pontos: np.ndarray) -> np.ndarray | None:
    """Quadrado centrado no nariz, com lado de RECORTE_ROSTO × a distância entre os ombros (em pixels),
    preenchido com preto onde sai do quadro. None sem pose ou com recorte pequeno demais."""
    h, w = rgb.shape[:2]
    nx, ny = pontos[NARIZ, 0] * w, pontos[NARIZ, 1] * h
    dx = (pontos[OMBRO_ESQ, 0] - pontos[OMBRO_DIR, 0]) * w
    dy = (pontos[OMBRO_ESQ, 1] - pontos[OMBRO_DIR, 1]) * h
    lado = RECORTE_ROSTO * float(np.hypot(dx, dy))
    if not np.isfinite([nx, ny, lado]).all() or lado < RECORTE_MIN_PX:
        return None
    lado = int(round(lado))
    x0, y0 = int(round(nx - lado / 2)), int(round(ny - lado / 2))
    xs, ys, xe, ye = max(0, x0), max(0, y0), min(w, x0 + lado), min(h, y0 + lado)
    if xe <= xs or ye <= ys:
        return None
    out = np.zeros((lado, lado, 3), dtype=np.uint8)
    out[ys - y0 : ye - y0, xs - x0 : xe - x0] = rgb[ys:ye, xs:xe]
    return out


class ExtratorRosto:
    """Só o FaceLandmarker, em modo IMAGE sobre o recorte da cabeça (o recorte muda a cada quadro, e o
    rastreio do modo VIDEO não vale para ele)."""

    def __init__(self, path: Path):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mp = mp
        self._face = vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(path)),
                running_mode=vision.RunningMode.IMAGE,
                num_faces=1,
                output_face_blendshapes=True,
                output_facial_transformation_matrixes=True,
            )
        )

    def rosto(self, rgb: np.ndarray, pontos: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(52 blendshapes, 3 ângulos da cabeça), NaN sem rosto."""
        recorte = recorte_cabeca(rgb, pontos)
        if recorte is None:
            return np.full(N_BLENDSHAPES, np.nan, dtype=np.float32), np.full(N_ANGULOS, np.nan, dtype=np.float32)
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=recorte)
        face = self._face.detect(image)
        return blendshapes(face), cabeca(face)

    def close(self) -> None:
        self._face.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Extrator:
    """Roda mãos e corpo em cada quadro (modo VIDEO; um Extrator por vídeo) e o rosto no recorte da
    cabeça. Sem o face_landmarker.task em `paths`, roda só mãos e corpo (como o extrator v1)."""

    def __init__(self, paths: dict[str, Path]):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mp = mp
        self._hands = vision.HandLandmarker.create_from_options(
            vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(paths["hand_landmarker.task"])),
                running_mode=vision.RunningMode.VIDEO,
                num_hands=2,
            )
        )
        self._pose = vision.PoseLandmarker.create_from_options(
            vision.PoseLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(paths["pose_landmarker_lite.task"])),
                running_mode=vision.RunningMode.VIDEO,
                num_poses=1,
            )
        )
        self._rosto = ExtratorRosto(paths["face_landmarker.task"]) if "face_landmarker.task" in paths else None

    def close(self) -> None:
        self._hands.close()
        self._pose.close()
        if self._rosto is not None:
            self._rosto.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def quadro(self, rgb: np.ndarray, ts: int):
        """Os pontos; com o rosto, (pontos, blendshapes, ângulos da cabeça)."""
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        pontos = montar_quadro(self._hands.detect_for_video(image, ts), self._pose.detect_for_video(image, ts))
        if self._rosto is None:
            return pontos
        return (pontos, *self._rosto.rosto(rgb, pontos))


def blendshapes(face) -> np.ndarray:
    """Resultado do FaceLandmarker → (52,) com os blendshapes do primeiro rosto, ou NaN sem rosto.
    Só `face_blendshapes` é lido: a malha (`face_landmarks`) nunca sai daqui."""
    out = np.full(N_BLENDSHAPES, np.nan, dtype=np.float32)
    if not face.face_blendshapes:
        return out
    categorias = face.face_blendshapes[0]
    if len(categorias) != N_BLENDSHAPES:
        raise ValueError(f"o modelo do rosto devolveu {len(categorias)} blendshapes, e não {N_BLENDSHAPES}")
    for i, c in enumerate(categorias):
        if c.category_name != BLENDSHAPES[i]:
            raise ValueError(f"blendshape {i} é {c.category_name!r}, esperado {BLENDSHAPES[i]!r}")
        out[i] = c.score
    return out


def cabeca(face) -> np.ndarray:
    """Resultado do FaceLandmarker → (3,) ângulos da cabeça em graus, ou NaN sem rosto. Da matriz de
    transformação, só a rotação é usada; a translação e a matriz nunca saem daqui."""
    mats = getattr(face, "facial_transformation_matrixes", None)
    if not face.face_blendshapes or not mats:
        return np.full(N_ANGULOS, np.nan, dtype=np.float32)
    return angulos(np.asarray(mats[0], dtype=np.float64)[:3, :3])


def angulos(r: np.ndarray) -> np.ndarray:
    """Matriz de rotação 3×3 (R = Rz(rolagem)·Ry(guinada)·Rx(arfagem)) → (guinada, arfagem, rolagem) em
    graus. As colunas são normalizadas antes, para tirar uma escala uniforme."""
    if r.shape != (3, 3) or not np.isfinite(r).all():
        return np.full(N_ANGULOS, np.nan, dtype=np.float32)
    norma = np.linalg.norm(r, axis=0)
    if (norma < 1e-9).any():
        return np.full(N_ANGULOS, np.nan, dtype=np.float32)
    r = r / norma
    guinada = np.arcsin(np.clip(-r[2, 0], -1.0, 1.0))
    arfagem = np.arctan2(r[2, 1], r[2, 2])
    rolagem = np.arctan2(r[1, 0], r[0, 0])
    return np.degrees([guinada, arfagem, rolagem]).astype(np.float32)


def montar_quadro(hands, pose) -> np.ndarray:
    """Resultado do MediaPipe → (N_PONTOS, 3), com NaN onde não houve detecção."""
    out = np.full((N_PONTOS, 3), np.nan, dtype=np.float32)
    if pose.pose_landmarks:
        lm = pose.pose_landmarks[0]
        out[POSE] = [(lm[i].x, lm[i].y, lm[i].z) for i in POSE_IDX]
    # Lado pela classificação do MediaPipe. Duas mãos com o mesmo lado: a de menor confiança vai
    # para o outro lado, se ele estiver livre.
    hands_found = sorted(
        ((h[0].score, h[0].category_name, lm) for h, lm in zip(hands.handedness, hands.hand_landmarks, strict=True)),
        key=lambda item: -item[0],
    )
    free = {"Left": MAO_ESQ, "Right": MAO_DIR}
    for _, side, lm in hands_found:
        slot = free.pop(side, None) or (free.pop(next(iter(free))) if free else None)
        if slot is not None:
            out[slot] = [(p.x, p.y, p.z) for p in lm]
    return out


def extrair(quadros: Iterable[tuple[np.ndarray, int]], extrator) -> Sequencia:
    """`extrator.quadro` devolve os pontos, ou (pontos, blendshapes[, ângulos da cabeça]) com o rosto."""
    pontos, rostos, cabecas, tempos, last, size = [], [], [], [], -1, (0, 0)
    for rgb, ts in quadros:
        ts = max(ts, last + 1)  # o modo VIDEO exige tempo estritamente crescente
        last = ts
        size = (rgb.shape[1], rgb.shape[0])
        saida = extrator.quadro(rgb, ts)
        p, r, c = (*saida, None, None)[:3] if isinstance(saida, tuple) else (saida, None, None)
        pontos.append(p)
        rostos.append(r)
        cabecas.append(c)
        tempos.append(ts)
    if not pontos:
        raise ValueError("vídeo sem quadros")
    rosto = cab = None
    if any(r is not None for r in rostos):
        vazio = np.full(N_BLENDSHAPES, np.nan, dtype=np.float32)
        rosto = np.stack([vazio if r is None else r for r in rostos]).astype(np.float32)
    if any(c is not None for c in cabecas):
        vazio = np.full(N_ANGULOS, np.nan, dtype=np.float32)
        cab = np.stack([vazio if c is None else c for c in cabecas]).astype(np.float32)
    return Sequencia(np.stack(pontos), np.asarray(tempos, dtype=np.int64), *size, rosto=rosto, cabeca=cab)


def rosto_sobre_pontos(
    quadros: Iterable[tuple[np.ndarray, int]], pontos: np.ndarray, tempo_ms: np.ndarray, largura: int, altura: int, extrator
) -> tuple[np.ndarray, np.ndarray]:
    """Passada só do rosto sobre pontos já extraídos (mãos e pose não mudam). Devolve (blendshapes,
    ângulos da cabeça). Os quadros do vídeo têm de bater um a um com os tempos e o tamanho já salvos;
    senão a passada para."""
    rostos, cabecas, last = [], [], -1
    for i, (rgb, ts) in enumerate(quadros):
        ts = max(ts, last + 1)  # o mesmo ajuste de extrair()
        last = ts
        if i >= len(tempo_ms) or ts != int(tempo_ms[i]) or rgb.shape[:2] != (altura, largura):
            raise ValueError(f"o quadro {i} do vídeo não bate com os pontos já extraídos")
        r, c = extrator.rosto(rgb, pontos[i])
        rostos.append(r)
        cabecas.append(c)
    if len(rostos) != len(tempo_ms):
        raise ValueError(f"o vídeo tem {len(rostos)} quadros, e os pontos, {len(tempo_ms)}")
    return np.stack(rostos).astype(np.float32), np.stack(cabecas).astype(np.float32)
