"""Retenção agendada (`DATA_RETENTION_DAYS`; docs/architecture.md).

Apaga, pela função `purge_expired` do banco, o que venceu há mais de N dias: sessões de famílias
mortas, tokens de uso único vencidos e chamadas vencidas, com participantes e convites.
- A API não tem DELETE nessas tabelas: a remoção só passa por essa função, com escopo fechado.
- **Agenda:** roda no lifespan uns minutos depois da subida e depois a cada
  `RETENTION_INTERVAL_HOURS`. Uma trava no Redis faz só um worker rodar por janela.
- **Cron:** também roda pelo `scripts/purge_expired`.
- **Log:** só as contagens, sem nenhum dado pessoal.
"""

import asyncio
import contextlib
import logging
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.kv import KeyValueStore
from src.db.session import DatabaseSessionManager

logger = logging.getLogger("src.retention")

PURGE = text("SELECT sessions, one_time_tokens, calls FROM public.purge_expired(:days)")
LOCK_KEY = "retention:run"
# Dá tempo para a API terminar de subir (e para os testes, que sobem e descem a API, nunca rodarem).
START_DELAY_SECONDS = 300


@dataclass(frozen=True)
class PurgeResult:
    sessions: int
    one_time_tokens: int
    calls: int


async def purge_expired(session: AsyncSession, days: int) -> PurgeResult:
    row = (await session.execute(PURGE, {"days": days})).one()
    return PurgeResult(sessions=row.sessions, one_time_tokens=row.one_time_tokens, calls=row.calls)


async def run_once(db: DatabaseSessionManager, kv: KeyValueStore, days: int, interval_seconds: int) -> PurgeResult | None:
    """Roda se nenhum outro worker rodou nesta janela. None quando a trava já estava tomada."""
    if await kv.incr(LOCK_KEY, max(60, interval_seconds - 60)) != 1:
        return None
    async with db.session() as session:
        result = await purge_expired(session, days)
    logger.info(
        "Retenção (%d dias): %d sessões, %d tokens de uso único e %d chamadas removidos",
        days, result.sessions, result.one_time_tokens, result.calls,
    )
    return result


async def retention_loop(
    db: DatabaseSessionManager, kv: KeyValueStore, days: int, interval_seconds: int, start_delay: float = START_DELAY_SECONDS
) -> None:
    await asyncio.sleep(start_delay)
    while True:
        try:
            await run_once(db, kv, days, interval_seconds)
        except Exception as exc:  # noqa: BLE001 - uma falha não pode derrubar a API; tenta na próxima janela
            logger.warning("Retenção falhou (%s); tenta de novo na próxima janela", type(exc).__name__)
        await asyncio.sleep(interval_seconds)


def start_retention(db: DatabaseSessionManager, kv: KeyValueStore, days: int, interval_hours: float) -> asyncio.Task[None]:
    return asyncio.create_task(retention_loop(db, kv, days, int(interval_hours * 3600)), name="retention")


async def stop_retention(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
