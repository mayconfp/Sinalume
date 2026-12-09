"""Teto diário de gasto com LLM em tokens, por usuário e somando todos (docs/security.md, "IA e LLM").

Os contadores ficam no Redis, por dia em UTC, e valem entre os workers. Cada uso de LLM tem o seu prefixo
e os seus limites (a tradução e o assistente não dividem o mesmo teto). Antes da chamada, `check` barra
quem já passou do limite; depois, `charge` soma o `usage` (ou o pior caso, sem `usage` confiável).
"""

import logging
from dataclasses import dataclass
from datetime import datetime

from src.core.kv import KeyValueStore
from src.errors.router import too_many_requests_error

logger = logging.getLogger("src.llm_budget")

# Os contadores são por dia (UTC); o TTL de 2 dias cobre a virada do dia.
BUDGET_TTL_SECONDS = 2 * 24 * 3600


def seconds_to_midnight_utc(now: datetime) -> int:
    return 24 * 3600 - (now.hour * 3600 + now.minute * 60 + now.second)


@dataclass(frozen=True)
class BudgetKeys:
    user: str
    all: str


@dataclass(frozen=True)
class TokenBudget:
    kv: KeyValueStore
    prefix: str
    user_limit: int
    global_limit: int
    detail: str

    def keys(self, user_key: str, now: datetime) -> BudgetKeys:
        day = now.strftime("%Y-%m-%d")
        return BudgetKeys(user=f"{self.prefix}:user:{user_key}:{day}", all=f"{self.prefix}:all:{day}")

    async def check(self, keys: BudgetKeys, now: datetime) -> None:
        used_user = int(await self.kv.get(keys.user) or 0)
        used_all = int(await self.kv.get(keys.all) or 0)
        which = None
        if used_all >= self.global_limit:
            which = "global"
        elif used_user >= self.user_limit:
            which = "usuário"
        if which is not None:
            # "tokens" é a contagem de uso do LLM, não credencial; `which` é só "global" ou "usuário".
            logger.warning("Teto diário de tokens atingido (%s, %s)", self.prefix, which)  # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
            raise too_many_requests_error(self.detail, retry_after=seconds_to_midnight_utc(now))

    async def charge(self, keys: BudgetKeys, tokens_used: int) -> None:
        if tokens_used <= 0:
            return
        await self.kv.incr_by(keys.user, tokens_used, BUDGET_TTL_SECONDS)
        await self.kv.incr_by(keys.all, tokens_used, BUDGET_TTL_SECONDS)
