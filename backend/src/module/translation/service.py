"""Glosa → frase em português (docs/ai-and-translation.md).

A glosa é dado, nunca instrução: chega validada pelo alfabeto de glosa (schemas.py) e vai ao LLM só
como JSON. Antes de cada chamada, o service confere o teto diário de tokens do usuário e o global; depois,
soma o `usage`. Se o LLM falhar, a resposta é 503 e a tela mostra a glosa, nunca uma frase inventada.
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from src.core.config import Settings
from src.core.kv import KeyValueStore
from src.core.llm_budget import TokenBudget
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import service_unavailable_error
from src.module.translation.llm import LlmClient, LlmError
from src.module.translation.schemas import TranslationOut

logger = logging.getLogger("src.translation")

DISABLED_DETAIL = "Tradução indisponível"
FAILED_DETAIL = "Não foi possível montar a frase"
BUDGET_DETAIL = "Limite de frases de hoje atingido"


@dataclass
class TranslationService:
    settings: Settings
    llm: LlmClient | None
    kv: KeyValueStore
    limiter: RateLimiter
    ip: str

    async def sentence(self, tokens: list[str], user_id: uuid.UUID) -> TranslationOut:
        await enforce_route_limit(
            self.limiter, self.settings.TRANSLATION_RATE_LIMIT, [f"translation:user:{user_id}", f"translation:ip:{self.ip}"]
        )
        if self.llm is None:
            raise service_unavailable_error(DISABLED_DETAIL)

        budget = TokenBudget(
            self.kv, "llm:tokens", self.settings.LLM_USER_BUDGET_LIMIT, self.settings.LLM_GLOBAL_DAILY_TOKENS, BUDGET_DETAIL
        )
        now = datetime.now(UTC)
        keys = budget.keys(str(user_id), now)
        await budget.check(keys, now)

        gloss = " ".join(tokens)
        started = time.perf_counter()
        try:
            result = await self.llm.sentence(gloss)
        except LlmError as exc:
            await budget.charge(keys, exc.tokens_used)
            # Só o tipo da falha, tamanhos e tempo: nunca a glosa nem a resposta.
            logger.warning(
                "LLM falhou (%s): %d tokens de glosa, %d tokens contados, %.0f ms",
                exc.kind, len(tokens), exc.tokens_used, (time.perf_counter() - started) * 1000,
            )
            raise service_unavailable_error(FAILED_DETAIL) from None
        await budget.charge(keys, result.tokens_used)
        logger.info(
            "Frase: %d tokens de glosa -> %d caracteres, %d tokens do LLM, %.0f ms",
            len(tokens), len(result.sentence), result.tokens_used, (time.perf_counter() - started) * 1000,
        )
        return TranslationOut(frase=result.sentence, glosa=gloss)
