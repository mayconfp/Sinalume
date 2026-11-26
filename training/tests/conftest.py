import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from treino.landmarks import MAO_DIR, MAO_ESQ, N_PONTOS, POSE


@pytest.fixture
def base(tmp_path: Path) -> Path:
    """Pasta de dados falsa, fora do repositório (tmp)."""
    d = tmp_path / "dados"
    d.mkdir()
    return d


def pontos_sinteticos(t: int = 40, maos_de: int = 10, maos_ate: int = 30, seed: int = 0) -> np.ndarray:
    """Sequência (T, 49, 3) com corpo em todos os quadros e mãos só no meio (repouso nas pontas)."""
    rng = np.random.default_rng(seed)
    p = np.full((t, N_PONTOS, 3), np.nan, dtype=np.float32)
    p[:, POSE] = rng.uniform(0.3, 0.7, (t, POSE.stop - POSE.start, 3))
    p[:, 1, :2] = (0.4, 0.5)  # ombro esquerdo
    p[:, 2, :2] = (0.6, 0.5)  # ombro direito
    p[maos_de:maos_ate, MAO_ESQ] = rng.uniform(0.3, 0.7, (maos_ate - maos_de, 21, 3))
    p[maos_de:maos_ate, MAO_DIR] = rng.uniform(0.3, 0.7, (maos_ate - maos_de, 21, 3))
    return p


class ExtratorFalso:
    """Devolve pontos sintéticos em vez de rodar o MediaPipe."""

    def __init__(self, *_, **__):
        self.n = 0
        self.seq = pontos_sinteticos(t=1000)

    def quadro(self, rgb, ts):
        self.n += 1
        return self.seq[self.n - 1]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def landmark(x, y, z=0.0):
    return SimpleNamespace(x=x, y=y, z=z)


def resultado_mao(lado: str, score: float, x: float):
    return SimpleNamespace(category_name=lado, score=score), [landmark(x, 0.5)] * 21


def escrever_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path
