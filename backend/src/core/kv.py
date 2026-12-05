"""Armazenamento chave-valor com TTL: bloqueio de força bruta e denylist de sessões.

Redis fora de `test` (vale entre os workers); memória só nos testes, como o rate limit.
As chaves nunca contêm e-mail nem token: só HMACs, UUIDs e IPs.
Qualquer erro do Redis sobe como `KeyValueUnavailableError`, e quem chama falha fechado (503).
"""

import time
from typing import Protocol

PREFIX = "sl:"


class KeyValueUnavailableError(RuntimeError):
    pass


class KeyValueStore(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def take(self, key: str) -> str | None: ...  # lê e apaga, atômico (GETDEL)
    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...
    async def incr(self, key: str, ttl_seconds: int) -> int: ...
    # Soma `amount` (>= 0); o TTL vale só quando a chave nasce (contadores por janela).
    async def incr_by(self, key: str, amount: int, ttl_seconds: int) -> int: ...
    async def ttl(self, key: str) -> int: ...
    async def delete(self, *keys: str) -> None: ...
    async def reset(self) -> None: ...
    async def close(self) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float]] = {}

    def _alive(self, key: str) -> tuple[str, float] | None:
        item = self._data.get(PREFIX + key)
        if item is None:
            return None
        if item[1] <= time.monotonic():
            del self._data[PREFIX + key]
            return None
        return item

    async def get(self, key: str) -> str | None:
        item = self._alive(key)
        return item[0] if item else None

    async def take(self, key: str) -> str | None:
        item = self._alive(key)
        self._data.pop(PREFIX + key, None)
        return item[0] if item else None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._data[PREFIX + key] = (value, time.monotonic() + ttl_seconds)

    async def incr(self, key: str, ttl_seconds: int) -> int:
        return await self.incr_by(key, 1, ttl_seconds)

    async def incr_by(self, key: str, amount: int, ttl_seconds: int) -> int:
        if amount < 0:
            raise ValueError("amount precisa ser >= 0")
        item = self._alive(key)
        if item is None:
            self._data[PREFIX + key] = (str(amount), time.monotonic() + ttl_seconds)
            return amount
        value = int(item[0]) + amount
        self._data[PREFIX + key] = (str(value), item[1])
        return value

    async def ttl(self, key: str) -> int:
        item = self._alive(key)
        return max(0, int(item[1] - time.monotonic() + 0.999)) if item else 0

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self._data.pop(PREFIX + key, None)

    async def reset(self) -> None:
        self._data.clear()

    async def close(self) -> None:
        return None


class RedisStore:
    def __init__(self, url: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)

    async def _run(self, coro):
        from redis.exceptions import RedisError

        try:
            return await coro
        except (RedisError, OSError) as exc:
            raise KeyValueUnavailableError(type(exc).__name__) from None

    async def get(self, key: str) -> str | None:
        return await self._run(self._redis.get(PREFIX + key))

    async def take(self, key: str) -> str | None:
        return await self._run(self._redis.getdel(PREFIX + key))

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self._run(self._redis.set(PREFIX + key, value, ex=max(1, ttl_seconds)))

    async def incr(self, key: str, ttl_seconds: int) -> int:
        return await self.incr_by(key, 1, ttl_seconds)

    async def incr_by(self, key: str, amount: int, ttl_seconds: int) -> int:
        if amount < 0:
            raise ValueError("amount precisa ser >= 0")

        async def _incr() -> int:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incrby(PREFIX + key, amount)
                pipe.expire(PREFIX + key, max(1, ttl_seconds), nx=True)  # TTL só quando a chave nasce
                value, _ = await pipe.execute()
            return int(value)

        return await self._run(_incr())

    async def ttl(self, key: str) -> int:
        value = await self._run(self._redis.ttl(PREFIX + key))
        return max(0, int(value))

    async def delete(self, *keys: str) -> None:
        if keys:
            await self._run(self._redis.delete(*(PREFIX + key for key in keys)))

    async def reset(self) -> None:
        async def _reset() -> None:
            async for key in self._redis.scan_iter(match=PREFIX + "*", count=500):
                await self._redis.delete(key)

        await self._run(_reset())

    async def close(self) -> None:
        await self._redis.aclose()


def create_store(environment: str, redis_url: str) -> KeyValueStore:
    return MemoryStore() if environment == "test" else RedisStore(redis_url)
