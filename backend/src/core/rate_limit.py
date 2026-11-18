"""Rate limit em ASGI puro (ver docs/adr/008-rate-limit-asgi-no-redis.md).

Confere o limite antes de chamar o app e repassa `receive`/`send` sem tocar na resposta:
funciona com streaming e WebSocket. Usa só a API pública (assíncrona) do `limits`.
"""

import logging
import math
import time
from collections.abc import Callable

from limits import RateLimitItem, parse
from limits.aio.strategies import FixedWindowRateLimiter
from limits.storage import storage_from_string
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from src.errors.router import service_unavailable_error, too_many_requests_error

logger = logging.getLogger("src.rate_limit")

WS_POLICY_VIOLATION = 1008
NAMESPACE = "global"


def rate_limit_keys(scope: Scope) -> list[str]:
    """Chaves contadas em separado: sempre o IP e, com usuário autenticado, também o usuário.

    `user_id` em `scope["state"]` vem do `user_resolver` do middleware (JWT do cookie de access)."""
    client = scope.get("client")
    keys = [f"ip:{client[0] if client else 'desconhecido'}"]
    user_id = scope.get("state", {}).get("user_id")
    if user_id:
        keys.append(f"user:{user_id}")
    return keys


class RateLimiter:
    def __init__(self, storage_uri: str, default_limit: str) -> None:
        options: dict = {}
        if storage_uri.startswith(("async+redis", "async+rediss")):
            options = {"implementation": "redispy", "wrap_exceptions": True}
        self.storage = storage_from_string(storage_uri, **options)
        self.strategy = FixedWindowRateLimiter(self.storage)  # type: ignore[arg-type]
        self.default: RateLimitItem = parse(default_limit)

    async def check(self, keys: list[str], item: RateLimitItem | None = None) -> int | None:
        """Conta um acesso em cada chave. Devolve None se liberado, ou os segundos de espera."""
        item = item or self.default
        blocked = [key for key in keys if not await self.strategy.hit(item, NAMESPACE, key)]
        if not blocked:
            return None
        stats = await self.strategy.get_window_stats(item, NAMESPACE, blocked[0])
        return max(1, math.ceil(stats.reset_time - time.time()))

    async def reset(self) -> None:
        await self.storage.reset()  # type: ignore[misc]


async def enforce_route_limit(limiter: RateLimiter, limit: str, keys: list[str]) -> None:
    """Limite extra de uma rota (além do global do middleware). Fail-closed: storage fora → 503.
    As chaves levam o prefixo da rota (ex.: `speech:user:<id>`) para não somar com o global."""
    try:
        wait = await limiter.check(keys, parse(limit))
    except Exception as exc:  # noqa: BLE001 - storage fora do ar: fail-closed
        logger.error("Rate limit da rota indisponível: %s", type(exc).__name__)
        raise service_unavailable_error() from None
    if wait is not None:
        raise too_many_requests_error(retry_after=wait)


class RateLimitMiddleware:
    def __init__(
        self, app: ASGIApp, limiter: RateLimiter, user_resolver: Callable[[Scope], str | None] | None = None
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.user_resolver = user_resolver

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        if self.user_resolver is not None:
            user_id = self.user_resolver(scope)
            if user_id:
                scope.setdefault("state", {})["user_id"] = user_id

        try:
            retry_after = await self.limiter.check(rate_limit_keys(scope))
        except Exception as exc:  # noqa: BLE001 - storage fora do ar: fail-closed
            logger.error("Rate limit indisponível: %s", type(exc).__name__)
            await self._reject(scope, receive, send, service_unavailable_error(), None)
            return

        if retry_after is None:
            await self.app(scope, receive, send)
        else:
            await self._reject(scope, receive, send, too_many_requests_error(), retry_after)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send, error, retry_after: int | None) -> None:
        if scope["type"] == "websocket":
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": WS_POLICY_VIOLATION})
            return
        headers = {"Retry-After": str(retry_after)} if retry_after else None
        response = JSONResponse({"detail": error.detail}, status_code=error.status_code, headers=headers)
        await response(scope, receive, send)
