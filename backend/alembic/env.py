"""Alembic assíncrono (asyncpg), no padrão do seatify-events, com duas diferenças:

- usa SÓ `DATABASE_MIGRATION_URL` (sinalume_owner, dono das tabelas). Nunca a DATABASE_URL da API;
- recusa rodar se as duas URLs forem iguais ou tiverem o mesmo usuário (a API não pode ser dona).

A URL vem do ambiente ou do .env da raiz, sem instanciar o Settings completo.
A URL nunca vai para o log (tem senha).
"""

import asyncio
import os
from logging.config import fileConfig
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import pool
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import create_async_engine

import src.db.registry  # noqa: F401 - registra todos os modelos no Base.metadata
from alembic import context
from src.db.base import Base

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _read(name: str) -> str:
    value = os.environ.get(name)
    if value is None:
        env_file = PROJECT_ROOT / ".env"
        if env_file.is_file():
            value = dotenv_values(env_file).get(name)
    return value or ""


def migration_url() -> str:
    url = _read("DATABASE_MIGRATION_URL")
    if not url:
        raise RuntimeError("DATABASE_MIGRATION_URL não definida (ambiente ou .env)")
    app_url = _read("DATABASE_URL")
    if app_url:
        migration, app = make_url(url), make_url(app_url)
        if migration == app or migration.username == app.username:
            raise RuntimeError(
                "DATABASE_MIGRATION_URL usa o mesmo usuário da DATABASE_URL: "
                "as migrações rodam só com o usuário dono, nunca com o da API"
            )
    return url


config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Gera o SQL sem conectar (`alembic upgrade head --sql`)."""
    context.configure(
        url=migration_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(migration_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    if os.name == "nt":  # asyncpg no Windows precisa do loop de seletores
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
