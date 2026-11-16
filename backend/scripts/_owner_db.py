"""Base dos scripts de operação (seed_admin, set_role): leitura restrita do ambiente e conexão como dono.

- Lê SÓ os nomes pedidos, do ambiente ou do .env da raiz (o resto do .env é ignorado). Não instancia
  o Settings da API: os scripts não precisam (nem devem ver) os demais segredos.
- Conecta com DATABASE_MIGRATION_URL (sinalume_owner) e confere que o usuário é o dono das tabelas.
- Nada de e-mail, hash, token ou URL nas mensagens.
"""

import asyncio
import os
from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"

OWNER_CHECK = text(
    "SELECT c.relowner = r.oid FROM pg_catalog.pg_class c"
    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    " JOIN pg_catalog.pg_roles r ON r.rolname = current_user"
    " WHERE n.nspname = 'public' AND c.relname = 'users'"
)


class ScriptError(RuntimeError):
    """Erro de operação com mensagem segura (sem dados pessoais nem segredos)."""


def read_config(
    names: tuple[str, ...], env_file: Path | None = DEFAULT_ENV_FILE, environ: Mapping[str, str] | None = None
) -> dict[str, str]:
    environ = os.environ if environ is None else environ
    file_values = dotenv_values(env_file) if env_file is not None and env_file.is_file() else {}
    config: dict[str, str] = {}
    for name in names:
        value = environ.get(name)
        if value is None:
            value = file_values.get(name)
        config[name] = value or ""
    return config


def require(config: Mapping[str, str], *names: str) -> None:
    missing = [name for name in names if not config.get(name)]
    if missing:
        raise ScriptError("variáveis ausentes: " + ", ".join(missing))


def owner_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, poolclass=pool.NullPool)


async def assert_is_owner(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        is_owner = (await conn.execute(OWNER_CHECK)).scalar()
    if not is_owner:
        raise ScriptError("DATABASE_MIGRATION_URL não é o usuário dono das tabelas (sinalume_owner)")


def run(coro) -> int:
    if os.name == "nt":  # asyncpg no Windows: loop de seletores, como no alembic/env.py
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(coro)
