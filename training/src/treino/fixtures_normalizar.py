"""Fixtures de paridade da normalização no navegador (docs/machine-learning.md), gerados pelo Python.

- `frontend/src/signs/constantes.ts`: as constantes da normalização e do extrator, geradas daqui (nunca
  copiadas à mão).
- `frontend/src/signs/__fixtures__/normalizar.json`: sequências **sintéticas** (nenhum dado real de pessoa)
  e as saídas do `normalizar.py` (com o rosto v2), mais matrizes de rotação e os ângulos do `angulos()`.

O Vitest compara o TypeScript com estas saídas; o `test_fixtures_normalizar.py` impede que fiquem velhas.

Uso: python -m treino.fixtures_normalizar
"""

import json
import sys
from pathlib import Path

import numpy as np

from treino import landmarks as lm
from treino import normalizar as nz
from treino.config import REPO_ROOT
from treino.exportar_signs import AO_VIVO

PASTA_FRONT = REPO_ROOT / "frontend" / "src" / "signs"
SEMENTE = 2026


def constantes() -> dict:
    return {
        "versao_normalizacao": nz.VERSAO_NORMALIZACAO,
        "versao_rosto": nz.VERSAO_ROSTO,
        "n_quadros": nz.N_QUADROS,
        "margem": nz.MARGEM,
        "n_pontos": lm.N_PONTOS,
        "n_atributos": nz.N_ATRIBUTOS,
        "n_atributos_rosto": nz.N_ATRIBUTOS_ROSTO_V2,
        "n_blendshapes": lm.N_BLENDSHAPES,
        "n_angulos": lm.N_ANGULOS,
        "limite_altura": nz.LIMITE_ALTURA,
        "limite_velocidade": nz.LIMITE_VELOCIDADE,
        "janela": nz.JANELA,
        "pose": [lm.POSE.start, lm.POSE.stop],
        "mao_esq": [lm.MAO_ESQ.start, lm.MAO_ESQ.stop],
        "mao_dir": [lm.MAO_DIR.start, lm.MAO_DIR.stop],
        "nariz": lm.NARIZ,
        "ombro_esq": lm.OMBRO_ESQ,
        "ombro_dir": lm.OMBRO_DIR,
        "pulso_esq": lm.PULSO_ESQ,
        "pulso_dir": lm.PULSO_DIR,
        "pose_idx": list(lm.POSE_IDX),
        "blendshapes_rosto": list(nz.BLENDSHAPES_ROSTO),
        "recorte_rosto": lm.RECORTE_ROSTO,
        "recorte_min_px": lm.RECORTE_MIN_PX,
        "altura_max": lm.ALTURA_MAX,
        "blendshapes": list(lm.BLENDSHAPES),
        # Os mesmos .task do treino; o worker confere o SHA-256 de cada um antes de usar
        "mediapipe": {m.nome: m.sha256 for m in lm.modelos().values()},
        # Recorte do sinal ao vivo (docs/machine-learning.md); os mesmos valores vão no signs.json
        "ao_vivo": dict(AO_VIVO),
    }


def sequencia(rng: np.random.Generator, n: int, fps: float = 30.0, irregular: bool = False) -> dict:
    """Uma pessoa sintética: ombros, cotovelos e pulsos, mãos em volta dos pulsos e um pouco de ruído."""
    t = np.arange(n) / fps
    if irregular:
        t = np.cumsum(rng.uniform(0.5, 1.5, n)) / fps
    pontos = np.full((n, lm.N_PONTOS, 3), np.nan)
    fase = rng.uniform(0, np.pi)
    pontos[:, lm.NARIZ, :2] = (0.5, 0.3)
    pontos[:, lm.OMBRO_ESQ, :2] = (0.62, 0.5)
    pontos[:, lm.OMBRO_DIR, :2] = (0.38, 0.5)
    pontos[:, 3, :2] = (0.68, 0.65)  # cotovelos
    pontos[:, 4, :2] = (0.32, 0.65)
    pulso_e = np.stack([0.62 + 0.05 * np.sin(4 * t + fase), 0.45 + 0.08 * np.cos(3 * t)], axis=1)
    pulso_d = np.stack([0.38 + 0.05 * np.cos(5 * t), 0.47 + 0.06 * np.sin(4 * t + fase)], axis=1)
    pontos[:, lm.PULSO_ESQ, :2] = pulso_e
    pontos[:, lm.PULSO_DIR, :2] = pulso_d
    forma = rng.normal(0, 0.02, (lm.N_MAO, 2))
    pontos[:, lm.MAO_ESQ, :2] = pulso_e[:, None] + forma
    pontos[:, lm.MAO_DIR, :2] = pulso_d[:, None] - forma
    pontos[:, :, :2] += rng.normal(0, 0.002, (n, lm.N_PONTOS, 2))
    pontos[:, :, 2] = rng.normal(0, 0.05, (n, lm.N_PONTOS))
    rosto = np.clip(rng.uniform(0, 0.3, (n, lm.N_BLENDSHAPES)) + rng.uniform(0, 0.4, lm.N_BLENDSHAPES), 0, 1)
    cabeca = rng.normal(0, 3, (n, lm.N_ANGULOS)) + rng.normal(0, 10, lm.N_ANGULOS)
    tempo = np.round(t * 1000).astype(np.int64)
    return {"largura": 1280, "altura": 720, "tempo_ms": tempo, "pontos": pontos, "rosto": rosto, "cabeca": cabeca}


def casos() -> list[tuple[str, dict]]:
    rng = np.random.default_rng(SEMENTE)
    maos = np.r_[lm.MAO_ESQ.start : lm.MAO_DIR.stop]
    trocadas = np.r_[lm.MAO_DIR.start : lm.MAO_DIR.stop, lm.MAO_ESQ.start : lm.MAO_ESQ.stop]
    out = [("normal", sequencia(rng, 40))]

    s = sequencia(rng, 30)
    s["pontos"][:, maos] = s["pontos"][:, trocadas]
    out.append(("maos_trocadas", s))

    s = sequencia(rng, 36)
    s["pontos"][:, lm.MAO_DIR, 1] = 1.0 + rng.normal(0, 0.0005, (36, lm.N_MAO))  # parada lá embaixo
    s["pontos"][:, lm.PULSO_DIR, 1] = 1.0
    out.append(("mao_em_repouso", s))

    s = sequencia(rng, 30)
    s["pontos"][:, lm.MAO_DIR, 1] -= 0.4  # parada no alto: não é repouso
    out.append(("mao_no_alto", s))

    s = sequencia(rng, 25)
    s["pontos"][:, lm.POSE] = np.nan
    out.append(("sem_corpo", s))

    s = sequencia(rng, 20)
    s["pontos"][:, maos] = np.nan
    out.append(("sem_maos", s))

    s = sequencia(rng, 20)
    s["pontos"][:] = np.nan
    out.append(("nada_detectado", s))

    out.append(("um_quadro", sequencia(rng, 1)))

    s = sequencia(rng, 30)
    s["rosto"][::3] = np.nan
    s["cabeca"][1::4] = np.nan
    out.append(("rosto_falhando", s))

    s = sequencia(rng, 30)
    s["rosto"][:] = np.nan
    s["cabeca"][:] = np.nan
    out.append(("sem_rosto", s))

    s = sequencia(rng, 40)
    s["pontos"][rng.random((40, lm.N_PONTOS)) < 0.03] = np.nan
    out.append(("nan_espalhado", s))

    out.append(("15fps", sequencia(rng, 20, fps=15)))
    out.append(("60fps", sequencia(rng, 60, fps=60)))
    out.append(("tempo_irregular", sequencia(rng, 30, irregular=True)))

    s = sequencia(rng, 30)
    s["pontos"][:, lm.MAO_DIR] = np.nan
    s["pontos"][:, lm.MAO_ESQ, 0] -= 0.24  # uma mão só, perto do pulso do outro lado
    out.append(("uma_mao_do_outro_lado", s))

    s = sequencia(rng, 50)
    s["pontos"][:12, maos] = np.nan
    s["pontos"][40:, maos] = np.nan
    out.append(("recorte_no_tempo", s))

    s = sequencia(rng, 30)
    s["largura"], s["altura"] = 720, 1280
    out.append(("retrato", s))
    return out


def lista(a, casas: int) -> list:
    """NaN → None (JSON), arredondado: o Python roda sobre os mesmos valores arredondados."""
    v = np.round(np.asarray(a, dtype=np.float64), casas)
    return np.where(np.isnan(v), None, v).tolist()


def gerar_casos() -> list[dict]:
    resultado = []
    for nome, s in casos():
        pontos = np.round(s["pontos"], 5)
        rosto, cabeca = np.round(s["rosto"], 5), np.round(s["cabeca"], 4)
        extra = nz.atributos_rosto(rosto, cabeca, s["tempo_ms"])
        saida = nz.normalizar(pontos, s["largura"], s["altura"], s["tempo_ms"], extra=extra)
        resultado.append({
            "nome": nome,
            "largura": s["largura"],
            "altura": s["altura"],
            "tempo_ms": s["tempo_ms"].tolist(),
            "pontos": lista(pontos[:, :, :2], 5),
            "rosto": lista(rosto, 5),
            "cabeca": lista(cabeca, 4),
            "saida": np.round(saida.astype(np.float64), 6).tolist(),
        })
    return resultado


def gerar_angulos() -> list[dict]:
    rng = np.random.default_rng(SEMENTE)
    mats = [np.eye(3), 3.7 * np.eye(3), np.zeros((3, 3))]
    for _ in range(6):
        q, _ = np.linalg.qr(rng.normal(size=(3, 3)))
        mats.append(q * np.sign(np.linalg.det(q)))
    return [{"r": np.round(m, 8).ravel().tolist(), "angulos": lista(lm.angulos(np.round(m, 8)), 5)} for m in mats]


def gerar(pasta: Path = PASTA_FRONT) -> None:
    (pasta / "__fixtures__").mkdir(parents=True, exist_ok=True)
    dados = {"casos": gerar_casos(), "angulos": gerar_angulos()}
    # Bytes exatos, sempre LF
    (pasta / "__fixtures__" / "normalizar.json").write_bytes((json.dumps(dados, separators=(",", ":")) + "\n").encode())
    (pasta / "constantes.ts").write_bytes(constantes_ts().encode())


def constantes_ts() -> str:
    corpo = json.dumps(constantes(), indent=2)
    return (
        "// Gerado por `python -m treino.fixtures_normalizar` a partir do normalizar.py e do landmarks.py.\n"
        "// Não editar à mão: o test_fixtures_normalizar.py confere que este arquivo é o que o gerador produz.\n"
        f"export const C = {corpo} as const;\n"
    )


def main(argv: list[str]) -> int:
    gerar()
    print(f"fixtures gravados em {PASTA_FRONT.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
