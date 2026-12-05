"""Fixture de paridade do extrator do backend (docs/balanceamento.md).

A extração no servidor (`backend/src/module/signs/extrator.py`) é um porte do extrator v4 daqui
(`treino.landmarks`). Este script roda as funções puras daqui (`montar_quadro`, `recorte_cabeca`,
`blendshapes`, `cabeca` e `angulos`) sobre entradas sintéticas e grava as entradas e as saídas em
`backend/tests/fixtures/signs/extrator.json`; o `backend/tests/test_signs_ao_vivo.py` confere que o porte
dá o mesmo resultado.

Sem dado real de pessoa: resultados do MediaPipe montados à mão, imagens geradas por fórmula e matrizes
sorteadas com semente fixa.

Uso: python -m treino.fixtures_extrator
"""

import hashlib
import json
import math
from types import SimpleNamespace

import numpy as np

from treino.config import REPO_ROOT
from treino.landmarks import BLENDSHAPES, angulos, blendshapes, cabeca, montar_quadro, recorte_cabeca

DESTINO = REPO_ROOT / "backend" / "tests" / "fixtures" / "signs" / "extrator.json"
SEMENTE = 2026


def imagem(largura: int, altura: int) -> np.ndarray:
    """Imagem determinística (a mesma fórmula no teste do backend)."""
    return ((np.arange(altura * largura * 3, dtype=np.int64) * 7919) % 251).astype(np.uint8).reshape(altura, largura, 3)


def _lista(a: np.ndarray) -> list:
    return [None if not math.isfinite(float(v)) else round(float(v), 7) for v in np.asarray(a, dtype=np.float64).reshape(-1)]


def _pontos(rng: np.random.Generator, n: int) -> list[list[float]]:
    return [[round(float(v), 6) for v in rng.uniform(0.05, 0.95, 3)] for _ in range(n)]


def _maos(lados: list[tuple[str, float]], rng: np.random.Generator) -> dict:
    return {"maos": [{"lado": lado, "score": score, "pontos": _pontos(rng, 21)} for lado, score in lados]}


def objetos_maos(caso: dict):
    """Entrada do fixture → o formato do resultado do HandLandmarker do MediaPipe."""
    return SimpleNamespace(
        handedness=[[SimpleNamespace(score=m["score"], category_name=m["lado"])] for m in caso["maos"]],
        hand_landmarks=[[SimpleNamespace(x=p[0], y=p[1], z=p[2]) for p in m["pontos"]] for m in caso["maos"]],
    )


def objetos_pose(caso: dict):
    corpo = caso.get("pose")
    return SimpleNamespace(pose_landmarks=[] if corpo is None else [[SimpleNamespace(x=p[0], y=p[1], z=p[2]) for p in corpo]])


def objetos_rosto(caso: dict):
    cats = caso.get("blendshapes")
    return SimpleNamespace(
        face_blendshapes=[] if cats is None else [[SimpleNamespace(category_name=n, score=s) for n, s in cats]],
        facial_transformation_matrixes=[np.asarray(m, dtype=np.float64) for m in caso.get("matrizes", [])],
    )


def gerar() -> str:
    rng = np.random.default_rng(SEMENTE)
    montar = []
    for lados, com_pose in [
        ([("Left", 0.9), ("Right", 0.8)], True),
        ([("Left", 0.6), ("Left", 0.95)], False),
        ([("Right", 0.7), ("Right", 0.9)], True),
        ([("Right", 0.99)], True),
        ([], True),
        ([], False),
        ([("Left", 0.5), ("Right", 0.4), ("Left", 0.3)], True),
    ]:
        caso = _maos(lados, rng)
        caso["pose"] = _pontos(rng, 33) if com_pose else None
        caso["saida"] = _lista(montar_quadro(objetos_maos(caso), objetos_pose(caso)))
        montar.append(caso)

    recortes = []
    for largura, altura, nariz, ombro_esq, ombro_dir in [
        (640, 480, (0.5, 0.3), (0.62, 0.55), (0.38, 0.55)),  # no meio
        (480, 640, (0.1, 0.1), (0.3, 0.3), (0.02, 0.3)),  # sai pelo canto: preto fora
        (640, 480, (0.5, 0.5), (0.505, 0.5), (0.5, 0.5)),  # pequeno demais
        (320, 240, (1.6, 0.5), (1.8, 0.7), (1.4, 0.7)),  # fora do quadro
        (641, 479, (0.333, 0.271), (0.51, 0.49), (0.17, 0.52)),  # metades no arredondamento
    ]:
        pontos = np.full((49, 3), np.nan, dtype=np.float32)
        pontos[0, :2], pontos[1, :2], pontos[2, :2] = nariz, ombro_esq, ombro_dir
        out = recorte_cabeca(imagem(largura, altura), pontos)
        recortes.append(
            {
                "largura": largura,
                "altura": altura,
                "pontos": _lista(pontos[:3, :2]),
                "forma": None if out is None else list(out.shape),
                "sha256": None if out is None else hashlib.sha256(out.tobytes()).hexdigest(),
            }
        )

    rostos = []
    nomes = list(BLENDSHAPES)
    for i in range(6):
        r = _rotacao(rng)
        escala = float(rng.uniform(0.5, 2.0))
        m = np.eye(4)
        m[:3, :3] = r * escala
        m[:3, 3] = rng.normal(0, 10, 3)
        caso = {
            "blendshapes": [[n, round(float(s), 6)] for n, s in zip(nomes, rng.uniform(0, 1, len(nomes)), strict=True)],
            "matrizes": [m.round(9).tolist()],
        }
        if i == 4:
            caso["matrizes"] = []  # rosto sem matriz: ângulos NaN
        if i == 5:
            caso = {"matrizes": [m.round(9).tolist()]}  # sem rosto: tudo NaN
        face = objetos_rosto(caso)
        caso["rosto"] = _lista(blendshapes(face))
        caso["cabeca"] = _lista(cabeca(face))
        rostos.append(caso)

    matrizes = []
    for r in [_rotacao(rng) * 3.0, np.zeros((3, 3)), np.full((3, 3), np.nan), _rotacao(rng)]:
        matrizes.append({"r": [[None if not math.isfinite(v) else v for v in linha] for linha in r.tolist()], "saida": _lista(angulos(r))})

    dados = {"montar": montar, "recortes": recortes, "rostos": rostos, "angulos": matrizes}
    return json.dumps(dados, ensure_ascii=False, separators=(",", ":")) + "\n"


def _rotacao(rng: np.random.Generator) -> np.ndarray:
    g, a, r = np.radians(rng.uniform(-60, 60, 3))
    rz = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
    ry = np.array([[math.cos(g), 0, math.sin(g)], [0, 1, 0], [-math.sin(g), 0, math.cos(g)]])
    rx = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    return rz @ ry @ rx


def main() -> None:
    texto = gerar()
    DESTINO.write_text(texto, encoding="utf-8", newline="\n")
    print(f"{DESTINO.name}: {len(texto)} caracteres")


if __name__ == "__main__":
    main()
