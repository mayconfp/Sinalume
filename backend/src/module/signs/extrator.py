"""Extração dos pontos no servidor, quando o aparelho está lento (docs/balanceamento.md).

Porte do extrator v4 do treino (`training/src/treino/landmarks.py`): os mesmos modelos (.task conferidos
por SHA-256 no startup), as mesmas opções (mãos e corpo no modo VIDEO, rosto no modo IMAGE sobre o
recorte da cabeça) e as mesmas funções puras (`montar_quadro`, `recorte_cabeca`, `blendshapes`, `cabeca`
e `angulos`), conferidas contra o treino por um fixture gerado lá (`tests/fixtures/signs/extrator.json`).

Do rosto, só os 52 blendshapes, os 3 ângulos da cabeça e se o rosto foi detectado. A malha de 478 pontos e
a matriz de transformação ficam só aqui dentro e são descartadas; nenhuma imagem é guardada.
"""

import os
import time
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

# Menos ruído do MediaPipe/LiteRT no log (só erros), como no treino.
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

VERSAO_EXTRATOR = 4
TAREFAS = ("hand_landmarker.task", "pose_landmarker_lite.task", "face_landmarker.task")

RECORTE_ROSTO = 2.5
RECORTE_MIN_PX = 16

POSE_IDX = (0, 11, 12, 13, 14, 15, 16)
N_MAO = 21
POSE = slice(0, len(POSE_IDX))
MAO_ESQ = slice(POSE.stop, POSE.stop + N_MAO)
MAO_DIR = slice(MAO_ESQ.stop, MAO_ESQ.stop + N_MAO)
N_PONTOS = MAO_DIR.stop  # 49
NARIZ = 0
OMBRO_ESQ, OMBRO_DIR = 1, 2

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
N_ANGULOS = 3  # guinada, arfagem e rolagem, em graus


@dataclass(frozen=True)
class Quadro:
    """O que sai de um quadro: só números, nenhuma imagem."""

    pontos: np.ndarray  # (49, 3) float32, NaN onde a parte não foi detectada
    rosto: np.ndarray  # (52,) float32, NaN sem rosto
    cabeca: np.ndarray  # (3,) float32 em graus, NaN sem rosto
    tempos: tuple[float, float, float]  # ms de mãos, corpo e rosto (NaN quando o rosto não rodou)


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


def blendshapes(face) -> np.ndarray:
    """Resultado do FaceLandmarker → (52,) com os blendshapes do primeiro rosto, ou NaN sem rosto.
    Só `face_blendshapes` é lido: a malha (`face_landmarks`) nunca sai daqui."""
    out = np.full(N_BLENDSHAPES, np.nan, dtype=np.float32)
    if not face.face_blendshapes:
        return out
    categorias = face.face_blendshapes[0]
    if len(categorias) != N_BLENDSHAPES:
        raise ValueError("o modelo do rosto devolveu outro número de blendshapes")
    for i, c in enumerate(categorias):
        if c.category_name != BLENDSHAPES[i]:
            raise ValueError("blendshape fora da ordem esperada")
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


class Extrator:
    """Mãos e corpo no modo VIDEO e o rosto no modo IMAGE sobre o recorte da cabeça, como no treino. Um
    por sessão (o modo VIDEO acompanha a mão de um quadro para o outro); criado e usado sempre na mesma
    thread da sessão. Os modelos vêm da memória (`model_asset_buffer`), já conferidos pelo SHA-256."""

    def __init__(self, modelos: Mapping[str, bytes]):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mp = mp
        criados: list = []
        try:
            criados.append(
                vision.HandLandmarker.create_from_options(
                    vision.HandLandmarkerOptions(
                        base_options=BaseOptions(model_asset_buffer=modelos["hand_landmarker.task"]),
                        running_mode=vision.RunningMode.VIDEO,
                        num_hands=2,
                    )
                )
            )
            criados.append(
                vision.PoseLandmarker.create_from_options(
                    vision.PoseLandmarkerOptions(
                        base_options=BaseOptions(model_asset_buffer=modelos["pose_landmarker_lite.task"]),
                        running_mode=vision.RunningMode.VIDEO,
                        num_poses=1,
                    )
                )
            )
            criados.append(
                vision.FaceLandmarker.create_from_options(
                    vision.FaceLandmarkerOptions(
                        base_options=BaseOptions(model_asset_buffer=modelos["face_landmarker.task"]),
                        running_mode=vision.RunningMode.IMAGE,
                        num_faces=1,
                        output_face_blendshapes=True,
                        output_facial_transformation_matrixes=True,
                    )
                )
            )
        except BaseException:
            for c in criados:
                c.close()
            raise
        self._hands, self._pose, self._face = criados

    def quadro(self, rgb: np.ndarray, ts: int) -> Quadro:
        """`rgb` (altura, largura, 3) uint8 contíguo; `ts` em ms, estritamente crescente."""
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        t0 = time.perf_counter()
        hands = self._hands.detect_for_video(image, ts)
        t1 = time.perf_counter()
        pose = self._pose.detect_for_video(image, ts)
        t2 = time.perf_counter()
        pontos = montar_quadro(hands, pose)
        rosto = np.full(N_BLENDSHAPES, np.nan, dtype=np.float32)
        cab = np.full(N_ANGULOS, np.nan, dtype=np.float32)
        tempo_rosto = float("nan")
        recorte = recorte_cabeca(rgb, pontos)
        if recorte is not None:
            t3 = time.perf_counter()
            face = self._face.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=recorte))
            tempo_rosto = (time.perf_counter() - t3) * 1000
            rosto, cab = blendshapes(face), cabeca(face)
        return Quadro(pontos, rosto, cab, ((t1 - t0) * 1000, (t2 - t1) * 1000, tempo_rosto))

    def close(self) -> None:
        self._hands.close()
        self._pose.close()
        self._face.close()
