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
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import service_unavailable_error, too_many_requests_error
from src.module.translation.llm import LlmClient, LlmError
from src.module.translation.schemas import TranslationOut

logger = logging.getLogger("src.translation")

DISABLED_DETAIL = "Tradução indisponível"
FAILED_DETAIL = "Não foi possível montar a frase"
BUDGET_DETAIL = "Limite de frases de hoje atingido"
# Os contadores são por dia (UTC); o TTL de 2 dias cobre a virada do dia.
BUDGET_TTL_SECONDS = 2 * 24 * 3600


def _seconds_to_midnight_utc(now: datetime) -> int:
    return 24 * 3600 - (now.hour * 3600 + now.minute * 60 + now.second)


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

        now = datetime.now(UTC)
        day = now.strftime("%Y-%m-%d")
        user_key = f"llm:tokens:user:{user_id}:{day}"
        global_key = f"llm:tokens:all:{day}"
        await self._check_budget(user_key, global_key, now)

        gloss = " ".join(tokens)
        started = time.perf_counter()
        try:
            result = await self.llm.sentence(gloss)
        except LlmError as exc:
            await self._charge(user_key, global_key, exc.tokens_used)
            # Só o tipo da falha, tamanhos e tempo: nunca a glosa nem a resposta.
            logger.warning(
                "LLM falhou (%s): %d tokens de glosa, %d tokens contados, %.0f ms",
                exc.kind, len(tokens), exc.tokens_used, (time.perf_counter() - started) * 1000,
            )
            raise service_unavailable_error(FAILED_DETAIL) from None
        await self._charge(user_key, global_key, result.tokens_used)
        logger.info(
            "Frase: %d tokens de glosa -> %d caracteres, %d tokens do LLM, %.0f ms",
            len(tokens), len(result.sentence), result.tokens_used, (time.perf_counter() - started) * 1000,
        )
        return TranslationOut(frase=result.sentence, glosa=gloss)

    async def _check_budget(self, user_key: str, global_key: str, now: datetime) -> None:
        used_user = int(await self.kv.get(user_key) or 0)
        used_all = int(await self.kv.get(global_key) or 0)
        which = None
        if used_all >= self.settings.LLM_GLOBAL_DAILY_TOKENS:
            which = "global"
        elif used_user >= self.settings.LLM_USER_BUDGET_LIMIT:
            which = "usuário"
        if which is not None:
            # "tokens" é a contagem de uso do LLM, não credencial; `which` é só "global" ou "usuário".
            logger.warning("Teto diário de tokens do LLM atingido (%s)", which)  # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
            raise too_many_requests_error(BUDGET_DETAIL, retry_after=_seconds_to_midnight_utc(now))

    async def _charge(self, user_key: str, global_key: str, tokens_used: int) -> None:
        if tokens_used <= 0:
            return
        await self.kv.incr_by(user_key, tokens_used, BUDGET_TTL_SECONDS)
        await self.kv.incr_by(global_key, tokens_used, BUDGET_TTL_SECONDS)
