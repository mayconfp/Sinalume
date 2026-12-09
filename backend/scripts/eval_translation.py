"""Avaliação do translation/ com o LLM real (docs/ai-and-translation.md, "Avaliação").

Uso (de backend/):  uv run --offline python -m scripts.eval_translation

- Roda as 40 glosas de backend/eval/glosa-frase.md pelo mesmo cliente e prompt da API (llm.py).
  As glosas foram escritas à mão: nenhum dado de usuário.
- A chave vem do .env (LLM_API_KEY) e nunca é impressa.
- Grava frases, tempos e tokens em spikes/glosa_frase/eval_<modelo>.json, fora do Git.
- Não dá nota: marca só diferenças objetivas (igual a uma aceita, negação, pontuação final). A nota é
  de quem revisa.
- Rodar a cada troca de modelo ou de prompt.
"""

import asyncio
import json
import statistics
import sys
import time
import unicodedata

from src.core.config import PROJECT_ROOT, get_settings
from src.module.translation.llm import LlmError, create_llm_client
from src.module.translation.schemas import TranslationIn

EVAL_FILE = PROJECT_ROOT / "backend" / "eval" / "glosa-frase.md"
OUT_DIR = PROJECT_ROOT / "spikes" / "glosa_frase"
NEGATION = ("não", "nunca", "nem", "jamais")


def read_eval() -> list[dict]:
    rows = []
    for line in EVAL_FILE.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0].isdigit():
            number, kind, gloss, expected, also = cells
            rows.append({"n": int(number), "tipo": kind, "glosa": gloss, "aceitas": [expected] + ([also] if also else [])})
    return rows


def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).lower().split())


def has_negation(text: str) -> bool:
    words = norm(text).replace(",", " ").replace(".", " ").replace("?", " ").replace("!", " ").split()
    return any(word in NEGATION for word in words)


def flags(accepted: list[str], got: str) -> list[str]:
    if norm(got) in {norm(item) for item in accepted}:
        return ["igual"]
    result = []
    if has_negation(accepted[0]) != has_negation(got):
        result.append("NEGAÇÃO DIFERENTE")
    if accepted[0].rstrip()[-1:] != got.rstrip()[-1:]:
        result.append("pontuação final diferente")
    return [*result, "revisar"]


async def main() -> int:
    settings = get_settings()
    client = create_llm_client(settings)
    if client is None:
        print("LLM_PROVIDER vazio no .env: nada a avaliar.")
        return 1
    rows = read_eval()
    entries, latencies, tokens_total, failures = [], [], 0, 0
    try:
        for row in rows:
            tokens = TranslationIn(tokens=row["glosa"].split()).tokens  # a mesma validação da rota
            started = time.perf_counter()
            try:
                result = await client.sentence(" ".join(tokens))
            except LlmError as exc:
                failures += 1
                tokens_total += exc.tokens_used
                entries.append({**row, "gerada": f"ERRO: {exc.kind}", "flags": ["erro"], "ms": None})
                continue
            latency = time.perf_counter() - started
            latencies.append(latency)
            tokens_total += result.tokens_used
            entries.append({**row, "gerada": result.sentence, "flags": flags(row["aceitas"], result.sentence),
                            "ms": round(latency * 1000)})
    finally:
        await client.aclose()

    ordered = sorted(latencies)
    summary = {
        "modelo": settings.LLM_MODEL,
        "reasoning_effort": settings.LLM_REASONING_EFFORT,
        "ok": len(latencies),
        "falhas": failures,
        "iguais": sum(entry["flags"] == ["igual"] for entry in entries),
        "negacao_diferente": sum("NEGAÇÃO DIFERENTE" in entry["flags"] for entry in entries),
        "mediana_ms": round(statistics.median(ordered) * 1000) if ordered else None,
        "p95_ms": round(ordered[max(0, round(0.95 * len(ordered)) - 1)] * 1000) if ordered else None,
        "tokens_total": tokens_total,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_model = "".join(char if char.isalnum() or char in ".-" else "_" for char in settings.LLM_MODEL)
    out = OUT_DIR / f"eval_{safe_model}.json"
    out.write_text(json.dumps({"resumo": summary, "entradas": entries}, ensure_ascii=False, indent=1), encoding="utf-8")
    for entry in entries:
        if entry["flags"] != ["igual"]:
            print(f"{entry['n']:>2} {entry['glosa']}\n   esperada: {entry['aceitas'][0]}\n   gerada:   {entry['gerada']}  {entry['flags']}")
    print(json.dumps(summary, ensure_ascii=False))
    print(f"Gravado em {out.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
