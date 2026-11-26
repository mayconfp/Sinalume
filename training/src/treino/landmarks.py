"""Extração de landmarks com o MediaPipe Tasks: mãos (HandLandmarker) e parte de cima do corpo
(PoseLandmarker). Sem rosto.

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

VERSAO_EXTRATOR = 1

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
OMBRO_ESQ, OMBRO_DIR = 1, 2  # posições de 11 e 12 dentro de POSE_IDX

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
        img = np.ascontiguousarray(np.rot90(img, k=rot // 90))
    return img


class Extrator:
    """Roda mãos e corpo em cada quadro. Um Extrator por vídeo (o modo VIDEO guarda o rastreio)."""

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

    def close(self) -> None:
        self._hands.close()
        self._pose.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def quadro(self, rgb: np.ndarray, ts: int) -> np.ndarray:
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        return montar_quadro(self._hands.detect_for_video(image, ts), self._pose.detect_for_video(image, ts))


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
    pontos, tempos, last, size = [], [], -1, (0, 0)
    for rgb, ts in quadros:
        ts = max(ts, last + 1)  # o modo VIDEO exige tempo estritamente crescente
        last = ts
        size = (rgb.shape[1], rgb.shape[0])
        pontos.append(extrator.quadro(rgb, ts))
        tempos.append(ts)
    if not pontos:
        raise ValueError("vídeo sem quadros")
    return Sequencia(np.stack(pontos), np.asarray(tempos, dtype=np.int64), *size)
