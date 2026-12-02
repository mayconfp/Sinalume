"""Fixtures de paridade do `signs/` (docs/machine-learning.md), gerados pelo Python e versionados.

- `backend/tests/fixtures/signs/`: um modelo pequeno de pesos aleatórios no formato da exportação, as
  entradas e as probabilidades do torch (sem rosto, com rosto e a fusão). O backend roda a GRU em numpy
  sobre eles.

Sem dado real de pessoa: as entradas são sintéticas.

Uso: python -m treino.fixtures_signs
"""

import json
import sys
from pathlib import Path

import numpy as np
import torch

from treino.config import REPO_ROOT
from treino.exportar_signs import AO_VIVO, escrever_checksums, gravar
from treino.modelos import ClassificadorGRU, prever_proba
from treino.normalizar import N_ATRIBUTOS, N_ATRIBUTOS_ROSTO_V2, N_QUADROS, VERSAO_NORMALIZACAO, VERSAO_ROSTO
from treino.rosto_v3 import fundir

PASTA_GRU = REPO_ROOT / "backend" / "tests" / "fixtures" / "signs"
CLASSES = ["AZUL", "CASA", "OI", "_NENHUM"]
PESO = 0.3
LIMITE = 0.4
SEMENTE = 2026


def _sortear(m: ClassificadorGRU, rng: np.random.Generator) -> None:
    """Pesos sorteados pelo numpy, que dá os mesmos bits em qualquer máquina (o `torch.randn` em CPU muda
    conforme as instruções do processador, e o fixture do CI não batia com o gerado no Windows)."""
    with torch.no_grad():
        for nome, t in m.state_dict().items():
            if not t.is_floating_point():
                continue
            if nome == "media":  # padronização não trivial, para o teste exercitar a conta
                v = rng.normal(0, 0.1, t.shape)
            elif nome == "desvio":
                v = rng.uniform(0.5, 1.5, t.shape)
            else:
                v = rng.uniform(-0.4, 0.4, t.shape)
            t.copy_(torch.from_numpy(v.astype(np.float32)))


def modelos() -> tuple[ClassificadorGRU, ClassificadorGRU]:
    rng = np.random.default_rng(SEMENTE)
    m1 = ClassificadorGRU(len(CLASSES), oculto=6, camadas=2, dropout=0.3, n_atributos=N_ATRIBUTOS)
    m3 = ClassificadorGRU(len(CLASSES), oculto=6, camadas=2, dropout=0.3,
                          n_atributos=N_ATRIBUTOS + N_ATRIBUTOS_ROSTO_V2, n_sinalizadores=3)
    for m in (m1, m3):
        _sortear(m, rng)
        m.eval()
    return m1, m3


def entradas() -> np.ndarray:
    rng = np.random.default_rng(SEMENTE)
    # 2 casas decimais: o JSON fica pequeno, e o torch roda sobre exatamente estes valores
    x = np.round(rng.normal(0, 1, (3, N_QUADROS, N_ATRIBUTOS + N_ATRIBUTOS_ROSTO_V2)), 2).astype(np.float32)
    x[1, :, N_ATRIBUTOS:] = 0.0  # sem rosto nenhum (atributos do rosto zerados)
    x[2] *= 0.0  # tudo zero
    return x


def esperado(m1: ClassificadorGRU, m3: ClassificadorGRU, x: np.ndarray) -> dict:
    p1 = prever_proba(m1, x[:, :, :N_ATRIBUTOS])
    p3 = prever_proba(m3, x)
    return {"x": np.round(x.astype(np.float64), 2).tolist(), "maos": p1.tolist(), "rosto": p3.tolist(), "fusao": fundir(p1, p3, PESO).tolist()}


def gerar(pasta: Path = PASTA_GRU) -> None:
    m1, m3 = modelos()
    info = {
        "classes": CLASSES, "nenhum": "_NENHUM", "peso_rosto": PESO, "limite": LIMITE, "n_quadros": N_QUADROS,
        "versao_extrator": 4, "versao_normalizacao": VERSAO_NORMALIZACAO, "versao_rosto": VERSAO_ROSTO,
        "modelos_mediapipe": {}, "semente": 0, "origem": {"maos": "fixture", "rosto": "fixture",
                                                          "configuracao": f"fusao-{PESO}"},
        "perfil": "fixture", "licencas": [], "ao_vivo": AO_VIVO,
    }
    hashes = gravar(pasta, m1, m3, info)
    escrever_checksums(pasta / "signs.sha256", hashes)
    x = entradas()
    (pasta / "esperado.json").write_bytes((json.dumps(esperado(m1, m3, x)) + "\n").encode("utf-8"))


def main(argv: list[str]) -> int:
    gerar()
    print(f"fixtures gravados em {PASTA_GRU.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
