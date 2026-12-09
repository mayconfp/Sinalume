"""Remoção definitiva das contas excluídas há mais de ACCOUNT_DELETION_GRACE_DAYS (LGPD).

Uso:  uv run python -m scripts.purge_deleted_accounts [--days N]

- A pessoa apaga a conta pela tela Conta: ela sai na hora (desativada, sessões derrubadas) e as linhas
  ficam até o fim do prazo, para desfazer um engano por suporte. Este script remove de vez.
- Conecta com DATABASE_MIGRATION_URL, o usuário dono: a API não tem DELETE em users, de propósito.
  Rode por cron, uma vez por dia (o agendamento entra com o deploy, ver docs/limitations.md).
- Sessões, tokens e o MFA caem em cascata; a auditoria fica, com user_id nulo.
- Mostra só a contagem.
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker

from scripts._owner_db import DEFAULT_ENV_FILE, ScriptError, owner_engine, read_config, require, run
from src.module.auth.service import purge_deleted_accounts

CONFIG_NAMES = ("DATABASE_MIGRATION_URL", "ACCOUNT_DELETION_GRACE_DAYS")
DEFAULT_DAYS = 30


def parse_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError:
        raise ScriptError("ACCOUNT_DELETION_GRACE_DAYS precisa ser um número inteiro") from None
    if not 1 <= days <= 365:
        raise ScriptError("ACCOUNT_DELETION_GRACE_DAYS precisa ficar entre 1 e 365")
    return days


async def purge(url: str, days: int) -> int:
    engine = owner_engine(url)  # NullPool: uma conexão só, fechada no fim
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session, session.begin():
            return await purge_deleted_accounts(session, days)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None, env_file: Path | None = DEFAULT_ENV_FILE) -> int:
    parser = argparse.ArgumentParser(prog="purge_deleted_accounts", description="Remove de vez as contas excluídas.")
    parser.add_argument("--days", help="prazo em dias (padrão: ACCOUNT_DELETION_GRACE_DAYS ou 30)")
    args = parser.parse_args(argv)
    config = read_config(CONFIG_NAMES, env_file)
    try:
        require(config, "DATABASE_MIGRATION_URL")
        days = parse_days(args.days or config["ACCOUNT_DELETION_GRACE_DAYS"] or str(DEFAULT_DAYS))
        removed = run(purge(config["DATABASE_MIGRATION_URL"], days))
    except ScriptError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    print(f"Contas excluídas há mais de {days} dias: {removed} removidas de vez.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
