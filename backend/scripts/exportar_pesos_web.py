"""Fixture de paridade do classificador no navegador (docs/machine-learning.md).

Lê o modelo pequeno de pesos aleatórios de `tests/fixtures/signs/` (o mesmo da paridade numpy × torch),
monta o arquivo `SGW1` com `src/module/signs/pesos_web.py` e grava em
`frontend/src/signs/__fixtures__/pesos-fixture.json` o arquivo (em base64, como a rota GET /signs/pesos
entrega), as entradas sintéticas e o que o numpy (e o torch, pelo `esperado.json`) dá para elas, para o
Vitest conferir o `classificador.ts`.

Sem dado real de pessoa. O `tests/test_signs_flow.py` confere que o arquivo versionado é exatamente o que
este script produz.

Uso: uv run python -m scripts.exportar_pesos_web
"""

import base64
import json
from pathlib import Path

import numpy as np

from src.module.signs import gru, pesos_web

BACKEND_DIR = Path(__file__).resolve().parents[1]
FIXTURE_MODELO = BACKEND_DIR / "tests" / "fixtures" / "signs"
DESTINO = BACKEND_DIR.parent / "frontend" / "src" / "signs" / "__fixtures__"
JSON = "pesos-fixture.json"


def gerar() -> str:
    modelo = gru.carregar(FIXTURE_MODELO)
    esperado = json.loads((FIXTURE_MODELO / "esperado.json").read_text(encoding="utf-8"))
    x = np.asarray(esperado["x"], dtype=np.float32)
    previsoes = []
    for janela in x:
        prev = modelo.prever(janela)
        previsoes.append({"sinal": prev.sinal, "top": [[s, round(p, 9)] for s, p in prev.top]})
    dados = {
        "sgw1_base64": base64.b64encode(pesos_web.montar(modelo)).decode("ascii"),
        "forma": list(x.shape),
        "x": [round(float(v), 9) for v in x.reshape(-1)],
        "maos": esperado["maos"],
        "rosto": esperado["rosto"],
        "fusao": esperado["fusao"],
        "previsoes": previsoes,
    }
    return json.dumps(dados, ensure_ascii=False, separators=(",", ":")) + "\n"


def main() -> None:
    texto = gerar()
    DESTINO.mkdir(parents=True, exist_ok=True)
    (DESTINO / JSON).write_text(texto, encoding="utf-8", newline="\n")
    print(f"{JSON}: {len(texto)} caracteres")


if __name__ == "__main__":
    main()
