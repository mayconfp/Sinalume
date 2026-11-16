"""Sessões assíncronas (asyncpg), no padrão do seatify-events.

- A API conecta só com DATABASE_URL (sinalume_app: sem superusuário, sem BYPASSRLS, sem ser dono).
- `expire_on_commit=False` evita IO implícito (MissingGreenlet) ao serializar depois do commit.
- `user_session()` abre a transação já com `app.user_id`: é o único caminho para tabelas com RLS.
  `set_config(..., true)` vale só para a transação (o equivalente parametrizável do SET LOCAL),
  então o contexto nunca vaza para a próxima requisição que reusar a conexão do pool.
"""

import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

SET_USER_CONTEXT = text("SELECT set_config('app.user_id', :user_id, true)")

# O usuário da API não pode ter nenhum destes atributos (verificado no startup).
PRIVILEGE_CHECK = text(
    """
    SELECT r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb,
           EXISTS (SELECT 1 FROM pg_catalog.pg_class c
                   JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'public' AND c.relowner = r.oid) AS owns_tables,
           EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member = r.oid) AS has_memberships
    FROM pg_catalog.pg_roles r
    WHERE r.rolname = current_user
    """
)


class DatabaseManagerNotInitializedError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("DatabaseSessionManager não está inicializado")


class UnsafeDatabaseRoleError(RuntimeError):
    pass


class DatabaseSessionManager:
    def __init__(self, url: str, engine_kwargs: dict[str, Any] | None = None) -> None:
        self._engine: AsyncEngine | None = create_async_engine(url, pool_pre_ping=True, **(engine_kwargs or {}))
        self._sessionmaker: async_sessionmaker[AsyncSession] | None = async_sessionmaker(
            bind=self._engine, autoflush=False, expire_on_commit=False
        )

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            raise DatabaseManagerNotInitializedError
        return self._engine

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
        self._engine = None
        self._sessionmaker = None

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        """Transação sem contexto de usuário: só para as funções SECURITY DEFINER de auth."""
        if self._sessionmaker is None:
            raise DatabaseManagerNotInitializedError
        async with self._sessionmaker() as session, session.begin():
            yield session

    @asynccontextmanager
    async def user_session(self, user_id: uuid.UUID) -> AsyncGenerator[AsyncSession]:
        """Transação com `app.user_id` aplicado: as políticas de RLS filtram pelas linhas do usuário."""
        async with self.session() as session:
            await set_user_context(session, user_id)
            yield session

    async def assert_least_privilege(self) -> None:
        """Fail-closed: a API não sobe se o usuário do banco puder contornar o RLS."""
        async with self.session() as session:
            row = (await session.execute(PRIVILEGE_CHECK)).one()
        problems = [name for name, value in row._mapping.items() if value]
        if problems:
            raise UnsafeDatabaseRoleError(
                "Usuário da DATABASE_URL com privilégios demais: " + ", ".join(sorted(problems))
            )


async def set_user_context(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(SET_USER_CONTEXT, {"user_id": str(user_id)})
