"""Segurança no banco: RLS + FORCE, privilégio mínimo, grants por coluna e funções SECURITY DEFINER.

Tudo como `sinalume_app` (o usuário da API), direto no sinalume_test. Os dados de apoio entram pelo
dono (sinalume_owner), como fariam as migrações e os scripts.
"""

import asyncio
import os
import secrets
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError, InvalidRequestError, ProgrammingError

from src.db.session import PRIVILEGE_CHECK, DatabaseSessionManager, UnsafeDatabaseRoleError
from src.module.auth.model import AuthSession, User
from tests.auth_support import active_user, csrf, register, unique_email, user_id_of
from tests.conftest import (
    BACKEND_DIR,
    PROJECT_ROOT,
    TEST_DATABASE_MIGRATION_URL,
    TEST_DATABASE_URL,
    read_dotenv,
    requires_db,
)

pytestmark = requires_db

RLS_TABLES = [
    "users", "auth_sessions", "auth_one_time_tokens", "audit_events", "auth_mfa", "auth_mfa_recovery_codes",
    "calls", "call_participants", "call_invites",
]
DEFINER_FUNCTIONS = [
    "auth_lookup_by_email",
    "auth_rotate_refresh",
    "auth_consume_token",
    "auth_record_event",
    "auth_consume_recovery_code",
    "rooms_is_participant",
    "rooms_accept_invite",
    "rooms_webhook_event",
    "purge_expired",
]
ROTATE = text(
    "SELECT outcome, user_id, session_id, family_id, role FROM public.auth_rotate_refresh(:old, :new, :expires_at)"
)


def _hmac() -> bytes:
    return secrets.token_bytes(32)


def _in(days: float = 14) -> datetime:
    return datetime.now(UTC) + timedelta(days=days)


async def _seed_user(owner_engine, *, status: str = "ACTIVE") -> uuid.UUID:
    user_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (id, email_hmac, email_encrypted, password_hash, status, terms_version,"
                " terms_accepted_at, adult_declared_at, created_at, updated_at)"
                " VALUES (:id, :h, 'x', 'x', :status, 't', now(), now(), now(), now())"
            ),
            {"id": user_id, "h": _hmac(), "status": status},
        )
    return user_id


async def _seed_session(
    owner_engine, user_id: uuid.UUID, family_id: uuid.UUID, token_hmac: bytes, *, used: bool = False,
    revoked: str | None = None,
) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO auth_sessions (id, user_id, family_id, token_hmac, expires_at, used_at, revoked_at,"
                " revoke_reason, created_at, updated_at)"
                " VALUES (:id, :u, :f, :h, now() + interval '14 days',"
                " CASE WHEN :used THEN now() END, CASE WHEN CAST(:reason AS varchar) IS NOT NULL THEN now() END,"
                " CAST(:reason AS varchar), now(), now())"
            ),
            {"id": session_id, "u": user_id, "f": family_id, "h": token_hmac, "used": used, "reason": revoked},
        )
    return session_id


async def _family_state(owner_engine, family_id: uuid.UUID) -> list[tuple]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT revoked_at IS NOT NULL, revoke_reason FROM auth_sessions WHERE family_id = :f ORDER BY created_at"),
            {"f": family_id},
        )
        return [tuple(row) for row in rows]


# --- RLS, FORCE e privilégio mínimo ---------------------------------------------------------------


async def test_tabelas_com_dado_de_usuario_tem_rls_e_force(app_engine):
    async with app_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'alembic_version'"
                )
            )
        ).all()
    assert sorted(row.relname for row in rows) == sorted(RLS_TABLES)  # tabela nova sem RLS reprova aqui
    assert all(row.relrowsecurity and row.relforcerowsecurity for row in rows), rows


async def test_usuario_da_api_tem_privilegio_minimo(app_engine):
    async with app_engine.connect() as conn:
        row = (await conn.execute(PRIVILEGE_CHECK)).one()
    assert not any(row._mapping.values()), dict(row._mapping)
    manager = DatabaseSessionManager(TEST_DATABASE_URL)
    try:
        await manager.assert_least_privilege()
    finally:
        await manager.close()


async def test_startup_recusa_usuario_dono_na_url_da_api(migrated_database):
    manager = DatabaseSessionManager(TEST_DATABASE_MIGRATION_URL)
    try:
        with pytest.raises(UnsafeDatabaseRoleError, match="owns_tables"):
            await manager.assert_least_privilege()
    finally:
        await manager.close()


async def test_sem_contexto_nenhuma_linha_e_visivel(app_engine, owner_engine, clean_db):
    user_id = await _seed_user(owner_engine)
    await _seed_session(owner_engine, user_id, uuid.uuid4(), _hmac())
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO auth_one_time_tokens (id, user_id, purpose, token_hmac, expires_at, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :u, 'VERIFY_EMAIL', :h, now() + interval '1 day', now(), now())"
            ),
            {"u": user_id, "h": _hmac()},
        )
        await conn.execute(
            text("INSERT INTO audit_events (id, user_id, action, created_at) VALUES (gen_random_uuid(), :u, 'x', now())"),
            {"u": user_id},
        )
    async with app_engine.connect() as conn:
        for table in RLS_TABLES:
            assert (await conn.execute(text(f"SELECT count(*) FROM public.{table}"))).scalar() == 0, table


async def test_com_contexto_de_a_nao_ve_linhas_de_b(app_engine, owner_engine, clean_db):
    alice, bob = await _seed_user(owner_engine), await _seed_user(owner_engine)
    await _seed_session(owner_engine, alice, uuid.uuid4(), _hmac())
    await _seed_session(owner_engine, bob, uuid.uuid4(), _hmac())
    async with app_engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(alice)})
        users = (await conn.execute(text("SELECT id FROM users"))).scalars().all()
        owners = (await conn.execute(text("SELECT DISTINCT user_id FROM auth_sessions"))).scalars().all()
        changed = (await conn.execute(text("UPDATE auth_sessions SET last_used_at = now() WHERE user_id = :b"),
                                      {"b": bob})).rowcount
    assert users == [alice] and owners == [alice] and changed == 0


async def test_contexto_nao_vaza_para_a_proxima_transacao(app_engine, owner_engine, clean_db):
    alice = await _seed_user(owner_engine)
    async with app_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(alice)})
            assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar() == 1
        async with conn.begin():  # mesma conexão (como no pool), transação nova
            assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar() == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
        "DELETE FROM users",
        "TRUNCATE users",
        "CREATE TABLE intrusa (id int)",
        "SELECT email_hmac FROM users",
        "SELECT token_hmac FROM auth_sessions",
        "SELECT token_hmac FROM auth_one_time_tokens",
        "SELECT code_hmac FROM auth_mfa_recovery_codes",
        "UPDATE auth_mfa_recovery_codes SET used_at = now()",
        "UPDATE auth_mfa SET user_id = gen_random_uuid()",
        "UPDATE auth_sessions SET mfa_at = now()",
        "SET ROLE sinalume_owner",
        "ALTER TABLE users DISABLE ROW LEVEL SECURITY",
    ],
)
async def test_api_nao_consegue(app_engine, statement):
    async with app_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="permission denied|must be owner|must be member"):
            await conn.execute(text(statement))


async def test_api_nao_e_membro_do_dono(app_engine):
    async with app_engine.connect() as conn:
        member = (await conn.execute(text("SELECT pg_has_role('sinalume_app', 'sinalume_owner', 'MEMBER')"))).scalar()
        memberships = (
            await conn.execute(
                text("SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member"
                     " WHERE r.rolname = 'sinalume_app'")
            )
        ).scalar()
    assert member is False and memberships == 0


# --- Endurecimento do papel da API (01-roles.sh) --------------------------------------------------


async def test_timeouts_e_limite_de_conexoes_do_usuario_da_api(app_engine):
    async with app_engine.connect() as conn:
        shown = {
            name: (await conn.execute(text(f"SHOW {name}"))).scalar()
            for name in ("statement_timeout", "idle_in_transaction_session_timeout", "lock_timeout",
                         "password_encryption")
        }
        limit = (await conn.execute(text("SELECT rolconnlimit FROM pg_roles WHERE rolname = current_user"))).scalar()
    assert shown == {
        "statement_timeout": "15s",
        "idle_in_transaction_session_timeout": "30s",
        "lock_timeout": "5s",
        "password_encryption": "scram-sha-256",
    }
    env = read_dotenv(PROJECT_ROOT / ".env")
    assert limit == int(env["POSTGRES_APP_CONNECTION_LIMIT"])


def test_limite_de_conexoes_cobre_o_pool_com_margem_pequena():
    env = read_dotenv(PROJECT_ROOT / ".env")
    if not env.get("POSTGRES_APP_CONNECTION_LIMIT"):
        pytest.skip("sem .env")
    pool = int(env["API_WORKERS"]) * (int(env["DB_POOL_SIZE"]) + int(env["DB_MAX_OVERFLOW"]))
    assert pool + 1 <= int(env["POSTGRES_APP_CONNECTION_LIMIT"]) <= pool + 5


def test_alembic_recusa_rodar_com_o_usuario_da_api(migrated_database):
    env = {
        **os.environ,
        "DATABASE_MIGRATION_URL": TEST_DATABASE_URL,
        "DATABASE_URL": TEST_DATABASE_URL,
        "PYTHONIOENCODING": "utf-8",
    }
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR, env=env, capture_output=True, encoding="utf-8", timeout=120,
    )
    assert result.returncode != 0
    assert "mesmo usuário" in result.stderr
    password = TEST_DATABASE_URL.split(":")[2].split("@")[0]
    assert password not in result.stderr and password not in result.stdout


# --- Grants por coluna x ORM (item 4) -------------------------------------------------------------


class _Statements:
    def __init__(self, engine) -> None:
        self.items: list[str] = []
        self.engine = engine.sync_engine

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._capture)
        return self

    def __exit__(self, *exc) -> None:
        event.remove(self.engine, "before_cursor_execute", self._capture)

    def _capture(self, conn, cursor, statement, parameters, context, executemany) -> None:
        self.items.append(statement)

    def assert_safe(self) -> None:
        assert self.items, "nenhum SQL capturado"
        for statement in self.items:
            upper = statement.upper()
            # As funções DEFINER (public.auth_...) recebem os HMACs como parâmetro; o resto nunca os lê.
            if upper.lstrip().startswith(("SELECT", "UPDATE", "DELETE")) and "PUBLIC.AUTH_" not in upper:
                assert "EMAIL_HMAC" not in upper, statement
                assert "TOKEN_HMAC" not in upper, statement
            assert "RETURNING" not in upper, statement


async def test_session_get_user_nao_seleciona_email_hmac(auth_client, auth_app, owner_engine):
    email = await active_user(auth_client, auth_app)
    user_id = await user_id_of(owner_engine, auth_app, email)
    db = auth_app.state.db
    with _Statements(db.engine) as captured:
        async with db.user_session(user_id) as session:
            user = await session.get(User, user_id)
            with pytest.raises(InvalidRequestError, match="raiseload"):  # acesso acidental falha no Python
                _ = user.email_hmac
    assert user is not None and user.id == user_id
    captured.assert_safe()
    assert any("FROM USERS" in s.upper() for s in captured.items)  # o SELECT foi capturado
    # Controle: pedir a coluna explicitamente dá permission denied (o grant é real).
    async with db.user_session(user_id) as session:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await session.execute(select(User.email_hmac))


async def test_listagem_de_sessoes_nao_seleciona_token_hmac(auth_client, auth_app, owner_engine):
    email = await active_user(auth_client, auth_app)
    user_id = await user_id_of(owner_engine, auth_app, email)
    with _Statements(auth_app.state.db.engine) as captured:
        response = await auth_client.get("/auth/sessions")
    assert response.status_code == 200 and len(response.json()) == 1
    captured.assert_safe()
    assert any("FROM AUTH_SESSIONS" in s.upper() for s in captured.items)  # o SELECT foi capturado
    async with auth_app.state.db.user_session(user_id) as session:
        row = (await session.execute(select(AuthSession))).scalar_one()
        with pytest.raises(InvalidRequestError, match="raiseload"):
            _ = row.token_hmac


async def test_cadastro_login_e_logout_sem_select_nem_returning_das_colunas_protegidas(auth_client, auth_app):
    with _Statements(auth_app.state.db.engine) as captured:
        email = unique_email()
        assert (await register(auth_client, email)).status_code == 202
        assert (await register(auth_client, email)).status_code == 202  # caminho do e-mail existente
        await active_user(auth_client, auth_app)
        assert (await auth_client.post("/auth/refresh", headers=csrf(auth_client))).status_code == 200
        assert (await auth_client.post("/auth/logout", headers=csrf(auth_client))).status_code == 200
    captured.assert_safe()
    inserts = [s for s in captured.items if s.lstrip().upper().startswith("INSERT INTO USERS")]
    assert inserts and all(" role" not in s.split("VALUES")[0].lower() for s in inserts)


# --- Funções SECURITY DEFINER (item 6) ------------------------------------------------------------


async def test_funcoes_definer_tem_search_path_fixo_e_sem_execute_publico(app_engine):
    async with app_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT p.proname, p.prosecdef, p.proconfig, p.proacl IS NOT NULL AS has_acl,"
                    " EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0) AS public_exec"
                    " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                    " WHERE n.nspname = 'public' AND p.proname = ANY(:names)"
                ),
                {"names": DEFINER_FUNCTIONS},
            )
        ).all()
    assert sorted(row.proname for row in rows) == sorted(DEFINER_FUNCTIONS)
    for row in rows:
        assert row.prosecdef, row.proname
        assert row.proconfig == ["search_path=pg_catalog, pg_temp"], row.proname
        assert row.has_acl and not row.public_exec, row.proname


async def test_reuso_de_refresh_derruba_a_familia(app_engine, owner_engine, clean_db):
    user_id = await _seed_user(owner_engine)
    family, other_family = uuid.uuid4(), uuid.uuid4()
    used_token = _hmac()
    await _seed_session(owner_engine, user_id, family, used_token, used=True)
    await _seed_session(owner_engine, user_id, family, _hmac())  # filho ainda válido
    await _seed_session(owner_engine, user_id, other_family, _hmac())  # outro aparelho
    async with app_engine.begin() as conn:
        row = (await conn.execute(ROTATE, {"old": used_token, "new": _hmac(), "expires_at": _in()})).one()
    assert (row.outcome, row.user_id, row.family_id, row.session_id) == ("reuse", user_id, family, None)
    assert await _family_state(owner_engine, family) == [(True, "reuse_detected"), (True, "reuse_detected")]
    assert await _family_state(owner_engine, other_family) == [(False, None)]


async def test_token_so_revogado_apenas_falha(app_engine, owner_engine, clean_db):
    user_id = await _seed_user(owner_engine)
    family, other_family = uuid.uuid4(), uuid.uuid4()
    revoked_token = _hmac()
    await _seed_session(owner_engine, user_id, family, revoked_token, revoked="logout")
    await _seed_session(owner_engine, user_id, other_family, _hmac())
    async with app_engine.begin() as conn:
        row = (await conn.execute(ROTATE, {"old": revoked_token, "new": _hmac(), "expires_at": _in()})).one()
    assert (row.outcome, row.user_id, row.family_id) == ("invalid", None, None)
    assert await _family_state(owner_engine, family) == [(True, "logout")]  # não virou reuse_detected
    assert await _family_state(owner_engine, other_family) == [(False, None)]  # nada mais caiu
    async with owner_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM auth_sessions"))).scalar() == 2  # sem filho


async def test_duas_rotacoes_concorrentes_do_mesmo_token(app_engine, owner_engine, clean_db):
    """A primeira segura o FOR UPDATE; a segunda espera, vê used_at e trata como reuso."""
    user_id = await _seed_user(owner_engine)
    family, token = uuid.uuid4(), _hmac()
    await _seed_session(owner_engine, user_id, family, token)

    async with app_engine.connect() as first:
        await first.begin()
        winner = (await first.execute(ROTATE, {"old": token, "new": _hmac(), "expires_at": _in()})).one()

        async def second_rotation():
            async with app_engine.begin() as second:
                return (await second.execute(ROTATE, {"old": token, "new": _hmac(), "expires_at": _in()})).one()

        loser_task = asyncio.create_task(second_rotation())
        await asyncio.sleep(0.3)
        assert not loser_task.done()  # bloqueada no lock da linha
        await first.commit()
        loser = await asyncio.wait_for(loser_task, timeout=5)

    assert (winner.outcome, loser.outcome) == ("ok", "reuse")
    state = await _family_state(owner_engine, family)
    assert len(state) == 2 and all(revoked for revoked, _ in state)  # inclusive o filho recém-criado


async def test_rotacoes_simultaneas_soltas_no_maximo_uma_ok(app_engine, owner_engine, clean_db):
    user_id = await _seed_user(owner_engine)
    family, token = uuid.uuid4(), _hmac()
    await _seed_session(owner_engine, user_id, family, token)

    async def rotate():
        async with app_engine.begin() as conn:
            return (await conn.execute(ROTATE, {"old": token, "new": _hmac(), "expires_at": _in()})).one().outcome

    outcomes = sorted(await asyncio.gather(rotate(), rotate(), rotate()))
    assert outcomes == ["ok", "reuse", "reuse"]
    assert all(revoked for revoked, _ in await _family_state(owner_engine, family))


@pytest.mark.parametrize(("days", "accepted"), [(29.9, True), (30.5, False), (365, False)])
async def test_validade_do_refresh_acima_de_30_dias_e_recusada(app_engine, owner_engine, clean_db, days, accepted):
    user_id = await _seed_user(owner_engine)
    token = _hmac()
    await _seed_session(owner_engine, user_id, uuid.uuid4(), token)
    async with app_engine.connect() as conn:
        if accepted:
            row = (await conn.execute(ROTATE, {"old": token, "new": _hmac(), "expires_at": _in(days)})).one()
            assert row.outcome == "ok"
        else:
            with pytest.raises(DBAPIError, match="validade do refresh acima do permitido"):
                await conn.execute(ROTATE, {"old": token, "new": _hmac(), "expires_at": _in(days)})


@pytest.mark.parametrize("purpose", ["ADMIN", "reset_password", "", "VERIFY_EMAIL' OR '1'='1"])
async def test_consume_token_recusa_proposito_fora_da_lista(app_engine, purpose):
    async with app_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="propósito inválido"):
            await conn.execute(text("SELECT public.auth_consume_token(:h, :p)"), {"h": _hmac(), "p": purpose})


async def test_consume_token_dos_propositos_validos_e_uso_unico(app_engine, owner_engine, clean_db):
    user_id = await _seed_user(owner_engine)
    token = _hmac()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO auth_one_time_tokens (id, user_id, purpose, token_hmac, expires_at, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :u, 'RESET_PASSWORD', :h, now() + interval '15 minutes', now(), now())"
            ),
            {"u": user_id, "h": token},
        )
    consume = text("SELECT public.auth_consume_token(:h, :p)")
    async with app_engine.begin() as conn:
        assert (await conn.execute(consume, {"h": token, "p": "VERIFY_EMAIL"})).scalar() is None  # outro propósito
        assert (await conn.execute(consume, {"h": token, "p": "RESET_PASSWORD"})).scalar() == user_id
        assert (await conn.execute(consume, {"h": token, "p": "RESET_PASSWORD"})).scalar() is None  # já usado


@pytest.mark.parametrize("action", ["admin_seeded", "role_changed", "login", "", "login_failed; DROP TABLE users"])
async def test_record_event_recusa_acao_fora_da_lista(app_engine, action):
    async with app_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="ação de auditoria não permitida"):
            await conn.execute(
                text("SELECT public.auth_record_event(NULL, :a, NULL, NULL)"), {"a": action}
            )


async def test_record_event_aceita_acao_da_lista_e_limita_request_id(app_engine, owner_engine, clean_db):
    record = text("SELECT public.auth_record_event(NULL, 'login_failed', :rid, NULL)")
    async with app_engine.begin() as conn:
        await conn.execute(record, {"rid": "a" * 64})
    async with app_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="request_id grande demais"):
            await conn.execute(record, {"rid": "a" * 65})
    async with owner_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM audit_events"))).scalar() == 1


async def test_lookup_por_email_ignora_conta_excluida(app_engine, owner_engine, clean_db):
    email_hmac = _hmac()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (id, email_hmac, email_encrypted, password_hash, status, terms_version,"
                " terms_accepted_at, adult_declared_at, created_at, updated_at, deleted_at)"
                " VALUES (gen_random_uuid(), :h, 'x', 'x', 'DISABLED', 't', now(), now(), now(), now(), now())"
            ),
            {"h": email_hmac},
        )
    async with app_engine.connect() as conn:
        rows = (await conn.execute(text("SELECT * FROM public.auth_lookup_by_email(:h)"), {"h": email_hmac})).all()
    assert rows == []
