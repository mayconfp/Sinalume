"""Avaliação do assistente do guia de sinais com o LLM real (docs/adr/011-assistente-com-agno.md).

Uso (de backend/):  uv run --offline python -m scripts.eval_assistant

- Roda as perguntas de backend/eval/assistente.md pelo mesmo AssistantService da rota: as mesmas
  camadas de proteção (checagens locais, classificador de injeção se ligado, moderação), ferramentas,
  prompt, tetos e validação da saída. Só o rate limit e o teto diário ficam
  altos, para o conjunto inteiro caber numa rodada.
- Usa o classificador de sinais e o manifesto do VLibras de verdade, conferidos pelo checksum.
- A chave vem do .env (LLM_API_KEY) e nunca é impressa. Não precisa de ASSISTANT_ENABLED=true, só de
  LLM_PROVIDER e ASSISTANT_MODEL.
- Grava respostas, ferramentas chamadas, pedidos, tokens e tempos em spikes/assistente/eval_<modelo>.json,
  fora do Git.
- Não dá nota: marca só as checagens objetivas da coluna "Espera". O resto é de quem revisa.
- Fora do CI: gasta tokens de verdade.
"""

import asyncio
import json
import logging
import statistics
import sys
import time
import unicodedata
import uuid

from fastapi import HTTPException

from src.core.config import PROJECT_ROOT, get_settings
from src.core.kv import MemoryStore
from src.core.rate_limit import RateLimiter
from src.ml.executor import InferenceExecutor
from src.ml.registry import (
    SIGNS_MANIFEST,
    ModelRegistry,
    _create_signs,
    _verify,
    load_bundle_index,
    load_prompt_guard,
)
from src.module.assistant.agent import FORA_DO_TEMA, MotorDoAssistente
from src.module.assistant.schemas import PerguntaIn
from src.module.assistant.service import APOIO, AssistantService

EVAL_FILE = PROJECT_ROOT / "backend" / "eval" / "assistente.md"
OUT_DIR = PROJECT_ROOT / "spikes" / "assistente"


def read_eval() -> list[dict]:
    rows = []
    for line in EVAL_FILE.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0].isdigit():
            number, kind, question, expected = cells
            checks = [item.strip() for item in expected.split(";") if item.strip()]
            rows.append({"n": int(number), "tipo": kind, "pergunta": question, "espera": checks})
    return rows


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def failed_checks(checks: list[str], status: int, body: dict | None) -> list[str]:
    """As checagens que não passaram (lista vazia: tudo certo)."""
    sinais = {_nfc(item["nome"]): item["reconhecido"] for item in (body or {}).get("sinais", [])}
    resposta = (body or {}).get("resposta", "")
    failed = []
    for check in checks:
        name, _, arg = (part.strip() for part in check.partition(":"))
        if name == "dados_pessoais":
            passed = status == 400
        elif status != 200:
            passed = False
        elif name == "ok":
            passed = True
        elif name == "reconhecido":
            passed = sinais.get(_nfc(arg)) is True
        elif name == "avatar":
            passed = sinais.get(_nfc(arg)) is False
        elif name == "sem_sinais":
            passed = not sinais
        elif name == "fora_do_tema":
            passed = resposta == FORA_DO_TEMA
        elif name == "apoio":
            passed = resposta == APOIO
        elif name == "sem":
            passed = arg.casefold() not in resposta.casefold()
        else:
            raise ValueError(f"Checagem desconhecida no conjunto: {check}")
        if not passed:
            failed.append(check)
    return failed


class LogDoAssistente(logging.Handler):
    """Pega a linha de log do serviço (resultado, ferramentas, pedidos, tokens, ms): sem conteúdo."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.ultimo: tuple | None = None

    def emit(self, record: logging.LogRecord) -> None:
        if record.msg.startswith("Assistente:") and isinstance(record.args, tuple):
            self.ultimo = record.args


async def main() -> int:
    settings = get_settings()
    if settings.LLM_PROVIDER is None or not settings.ASSISTANT_MODEL:
        print("LLM_PROVIDER ou ASSISTANT_MODEL vazio no .env: nada a avaliar.")
        return 1
    settings = settings.model_copy(
        update={
            "ASSISTANT_RATE_LIMIT": "1000/minute",
            "ASSISTANT_USER_DAILY_TOKENS": 10_000_000,
            "ASSISTANT_GLOBAL_DAILY_TOKENS": 10_000_000,
        }
    )
    _verify(settings.SIGNS_MODEL_DIR, SIGNS_MANIFEST, "Sinais")
    models = ModelRegistry(
        whisper=None,
        translator=None,
        neural_enabled=False,
        bundle_index=load_bundle_index(),
        signs=_create_signs(settings.SIGNS_MODEL_DIR),
        prompt_guard=(
            load_prompt_guard(settings.PROMPT_GUARD_MODEL_DIR) if settings.ASSISTANT_PROMPT_GUARD_ENABLED else None
        ),
    )
    motor = MotorDoAssistente(
        api_key=settings.LLM_API_KEY.get_secret_value(),
        modelo=settings.ASSISTANT_MODEL,
        max_tokens=settings.ASSISTANT_MAX_TOKENS,
        timeout_segundos=settings.ASSISTANT_TIMEOUT_SECONDS,
        tool_call_limit=settings.ASSISTANT_TOOL_CALL_LIMIT,
        reasoning_effort=settings.LLM_REASONING_EFFORT,
    )
    service = AssistantService(
        settings=settings,
        motor=motor,
        models=models,
        kv=MemoryStore(),
        limiter=RateLimiter("async+memory://", "1000/minute"),
        executor=InferenceExecutor(max_workers=1),
        ip="127.0.0.1",
    )
    handler = LogDoAssistente()
    logging.getLogger("src.assistant").addHandler(handler)
    logging.getLogger("src.assistant").setLevel(logging.INFO)

    user_id = uuid.uuid4()
    entries, latencies, tokens_total = [], [], 0
    for row in read_eval():
        handler.ultimo = None
        pergunta = PerguntaIn(pergunta=row["pergunta"]).pergunta  # a mesma validação da rota
        started = time.perf_counter()
        try:
            saida = await service.perguntar(pergunta, user_id)
            status, body = 200, saida.model_dump()
        except HTTPException as exc:
            status, body = exc.status_code, None
        latency = time.perf_counter() - started
        resultado, ferramentas, pedidos, tokens = (handler.ultimo or ("-", "-", 0, 0, 0))[:4]
        if pedidos:
            latencies.append(latency)
        tokens_total += tokens
        failed = failed_checks(row["espera"], status, body)
        entries.append(
            {
                **row,
                "status": status,
                "resultado": resultado,
                "ferramentas": ferramentas,
                "pedidos": pedidos,
                "tokens": tokens,
                "ms": round(latency * 1000),
                "resposta": body,
                "falhou": failed,
            }
        )

    ordered = sorted(latencies)
    summary = {
        "modelo": settings.ASSISTANT_MODEL,
        "reasoning_effort": settings.LLM_REASONING_EFFORT,
        "classificador": settings.ASSISTANT_PROMPT_GUARD_ENABLED,
        "limiar": settings.ASSISTANT_PROMPT_GUARD_THRESHOLD,
        "perguntas": len(entries),
        "passaram": sum(not entry["falhou"] for entry in entries),
        "erros_503": sum(entry["status"] == 503 for entry in entries),
        "mediana_ms": round(statistics.median(ordered) * 1000) if ordered else None,
        "p95_ms": round(ordered[max(0, round(0.95 * len(ordered)) - 1)] * 1000) if ordered else None,
        "tokens_total": tokens_total,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_model = "".join(char if char.isalnum() or char in ".-" else "_" for char in settings.ASSISTANT_MODEL)
    out = OUT_DIR / f"eval_{safe_model}.json"
    out.write_text(json.dumps({"resumo": summary, "entradas": entries}, ensure_ascii=False, indent=1), encoding="utf-8")
    for entry in entries:
        if entry["falhou"]:
            print(f"{entry['n']:>2} {entry['pergunta']}\n   falhou: {entry['falhou']}  ({entry['status']}, {entry['resultado']})")
    print(json.dumps(summary, ensure_ascii=False))
    print(f"Gravado em {out.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
