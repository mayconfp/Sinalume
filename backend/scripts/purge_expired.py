"""Retenção por cron: apaga o que venceu há mais de DATA_RETENTION_DAYS (docs/architecture.md).

Uso:  uv run python -m scripts.purge_expired [--days N]

- Conecta com DATABASE_URL, o usuário de privilégio mínimo da API. A remoção só passa pela função
  `purge_expired` do banco, que tem o escopo fechado; o script não tem DELETE direto.
- Lê só DATABASE_URL e DATA_RETENTION_DAYS (padrão 30).
- Mostra só as contagens.
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker

from scripts._owner_db import DEFAULT_ENV_FILE, ScriptError, owner_engine, read_config, require, run
from src.db.retention import PurgeResult, purge_expired

CONFIG_NAMES = ("DATABASE_URL", "DATA_RETENTION_DAYS")
DEFAULT_DAYS = 30


def parse_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError:
        raise ScriptError("DATA_RETENTION_DAYS precisa ser um número inteiro") from None
    if not 1 <= days <= 3650:
        raise ScriptError("DATA_RETENTION_DAYS precisa ficar entre 1 e 3650")
    return days


async def purge(url: str, days: int) -> PurgeResult:
    engine = owner_engine(url)  # NullPool: uma conexão só, fechada no fim
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session, session.begin():
            return await purge_expired(session, days)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None, env_file: Path | None = DEFAULT_ENV_FILE) -> int:
    parser = argparse.ArgumentParser(prog="purge_expired", description="Apaga sessões, tokens e chamadas vencidos.")
    parser.add_argument("--days", help="prazo em dias (padrão: DATA_RETENTION_DAYS ou 30)")
    args = parser.parse_args(argv)
    config = read_config(CONFIG_NAMES, env_file)
    try:
        require(config, "DATABASE_URL")
        days = parse_days(args.days or config["DATA_RETENTION_DAYS"] or str(DEFAULT_DAYS))
        result = run(purge(config["DATABASE_URL"], days))
    except ScriptError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    print(
        f"Retenção de {days} dias: {result.sessions} sessões, {result.one_time_tokens} tokens"
        f" e {result.calls} chamadas removidos."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
