"""Retenção agendada (docs/architecture.md): apaga só o vencido, pela função do banco.

- Sessões: só famílias inteiras mortas. A detecção de reuso continua valendo nas famílias vivas.
- Tokens de uso único e chamadas: os vencidos antes do corte. Participantes e convites saem junto.
- A API (sinalume_app) não apaga nada direto; a trava faz um worker só rodar por janela; uma falha não
  derruba a agenda.
"""

import asyncio
import secrets
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from scripts import purge_deleted_accounts as accounts_script
from scripts import purge_expired as script
from src.core.kv import MemoryStore
from src.db import retention
from src.db.retention import PurgeResult, purge_expired, retention_loop, run_once
from src.db.session import DatabaseSessionManager
from tests.conftest import TEST_DATABASE_MIGRATION_URL, TEST_DATABASE_URL, make_settings, requires_db

DAYS = 30


def _hmac() -> bytes:
    return secrets.token_bytes(32)


async def _user(conn) -> uuid.UUID:
    user_id = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO users (id, email_hmac, email_encrypted, password_hash, status, terms_version,"
            " terms_accepted_at, adult_declared_at, created_at, updated_at)"
            " VALUES (:id, :h, 'x', 'x', 'ACTIVE', 't', now(), now(), now(), now())"
        ),
        {"id": user_id, "h": _hmac()},
    )
    return user_id


async def _session(conn, user_id, family_id, *, expires_days: float, revoked_days_ago: float | None = None) -> None:
    await conn.execute(
        text(
            "INSERT INTO auth_sessions (id, user_id, family_id, token_hmac, expires_at, revoked_at, created_at, updated_at)"
            " VALUES (gen_random_uuid(), :u, :f, :h, now() + make_interval(days => :exp),"
            " CASE WHEN CAST(:rev AS float) IS NULL THEN NULL ELSE now() - make_interval(secs => CAST(:rev AS float) * 86400) END,"
            " now(), now())"
        ),
        {"u": user_id, "f": family_id, "h": _hmac(), "exp": expires_days, "rev": revoked_days_ago},
    )


async def _token(conn, user_id, *, expires_days: float) -> None:
    await conn.execute(
        text(
            "INSERT INTO auth_one_time_tokens (id, user_id, purpose, token_hmac, expires_at, created_at, updated_at)"
            " VALUES (gen_random_uuid(), :u, 'RESET_PASSWORD', :h, now() + make_interval(days => :exp), now(), now())"
        ),
        {"u": user_id, "h": _hmac(), "exp": expires_days},
    )


async def _call(conn, host, guest, *, expires_days: float) -> uuid.UUID:
    call_id = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO calls (id, host_user_id, livekit_room, expires_at, created_at, updated_at)"
            " VALUES (:id, :h, :room, now() + make_interval(days => :exp), now(), now())"
        ),
        {"id": call_id, "h": host, "room": "sala-" + secrets.token_hex(8), "exp": expires_days},
    )
    for user_id, role in ((host, "host"), (guest, "guest")):
        await conn.execute(
            text(
                "INSERT INTO call_participants (id, call_id, user_id, role, livekit_identity, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :c, :u, :r, :i, now(), now())"
            ),
            {"c": call_id, "u": user_id, "r": role, "i": "p-" + secrets.token_hex(8)},
        )
    await conn.execute(
        text(
            "INSERT INTO call_invites (id, call_id, token_hmac, expires_at, created_at, updated_at)"
            " VALUES (gen_random_uuid(), :c, :h, now() + make_interval(days => :exp), now(), now())"
        ),
        {"c": call_id, "h": _hmac(), "exp": expires_days},
    )
    return call_id


async def _count(conn, table: str) -> int:
    queries = {
        "auth_sessions": "SELECT count(*) FROM auth_sessions",
        "auth_one_time_tokens": "SELECT count(*) FROM auth_one_time_tokens",
        "calls": "SELECT count(*) FROM calls",
        "call_participants": "SELECT count(*) FROM call_participants",
        "call_invites": "SELECT count(*) FROM call_invites",
    }
    return int((await conn.execute(text(queries[table]))).scalar_one())


@pytest.fixture
async def seeded(owner_engine, clean_db):
    """Um pouco de tudo: o que venceu há mais de 30 dias e o que ainda vale ou venceu há pouco."""
    async with owner_engine.begin() as conn:
        host, guest = await _user(conn), await _user(conn)
        dead_family, mixed_family, revoked_long_ago, revoked_recently = (uuid.uuid4() for _ in range(4))
        # Família morta: as duas linhas venceram há 40 dias.
        await _session(conn, host, dead_family, expires_days=-40)
        await _session(conn, host, dead_family, expires_days=-40)
        # Família viva: uma linha velha (já trocada) e a atual. Fica inteira, para o reuso ser detectado.
        await _session(conn, host, mixed_family, expires_days=-40)
        await _session(conn, host, mixed_family, expires_days=10)
        # Revogada há 40 dias, ainda dentro da validade: morta.
        await _session(conn, guest, revoked_long_ago, expires_days=5, revoked_days_ago=40)
        # Revogada há 2 dias: fica até passar o prazo.
        await _session(conn, guest, revoked_recently, expires_days=5, revoked_days_ago=2)
        await _token(conn, host, expires_days=-40)
        await _token(conn, host, expires_days=-2)
        old_call = await _call(conn, host, guest, expires_days=-40)
        recent_call = await _call(conn, host, guest, expires_days=-2)
    return {"old_call": old_call, "recent_call": recent_call, "mixed_family": mixed_family}


@requires_db
async def test_apaga_so_o_vencido_ha_mais_do_prazo(app_engine, owner_engine, seeded):
    async with app_engine.begin() as conn:
        result = await purge_expired(conn, DAYS)  # como a API: sinalume_app
    assert result == PurgeResult(sessions=3, one_time_tokens=1, calls=1)
    async with owner_engine.connect() as conn:
        assert await _count(conn, "auth_sessions") == 3
        assert await _count(conn, "auth_one_time_tokens") == 1
        assert await _count(conn, "calls") == 1
        assert await _count(conn, "call_participants") == 2  # os da chamada velha saíram junto
        assert await _count(conn, "call_invites") == 1
        mixed = (
            await conn.execute(text("SELECT count(*) FROM auth_sessions WHERE family_id = :f"), {"f": seeded["mixed_family"]})
        ).scalar_one()
        assert mixed == 2
        remaining_call = (await conn.execute(text("SELECT id FROM calls"))).scalar_one()
        assert remaining_call == seeded["recent_call"]


@requires_db
async def test_rodar_de_novo_nao_apaga_mais_nada(app_engine, seeded):
    async with app_engine.begin() as conn:
        await purge_expired(conn, DAYS)
    async with app_engine.begin() as conn:
        assert await purge_expired(conn, DAYS) == PurgeResult(sessions=0, one_time_tokens=0, calls=0)


@requires_db
@pytest.mark.parametrize("days", [0, -1, 3651])
async def test_prazo_fora_do_intervalo_e_recusado(app_engine, clean_db, days):
    with pytest.raises(DBAPIError):
        async with app_engine.begin() as conn:
            await purge_expired(conn, days)


@requires_db
@pytest.mark.parametrize("table", ["auth_sessions", "auth_one_time_tokens", "calls", "call_participants", "call_invites"])
async def test_usuario_da_api_nao_apaga_direto(app_engine, seeded, table):
    statements = {
        "auth_sessions": "DELETE FROM auth_sessions",
        "auth_one_time_tokens": "DELETE FROM auth_one_time_tokens",
        "calls": "DELETE FROM calls",
        "call_participants": "DELETE FROM call_participants",
        "call_invites": "DELETE FROM call_invites",
    }
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_engine.begin() as conn:
            await conn.execute(text(statements[table]))


# --- agenda ------------------------------------------------------------------------------------------


@requires_db
async def test_trava_faz_so_um_worker_rodar_por_janela(seeded):
    kv = MemoryStore()
    db = DatabaseSessionManager(TEST_DATABASE_URL)
    try:
        first = await run_once(db, kv, DAYS, 6 * 3600)
        second = await run_once(db, kv, DAYS, 6 * 3600)
    finally:
        await db.close()
    assert first == PurgeResult(sessions=3, one_time_tokens=1, calls=1)
    assert second is None


async def test_falha_nao_derruba_a_agenda_e_nao_loga_detalhe(monkeypatch, caplog):
    calls = 0

    async def failing(*_args):
        nonlocal calls
        calls += 1
        raise RuntimeError("detalhe interno com dado")

    monkeypatch.setattr(retention, "run_once", failing)
    task = asyncio.create_task(retention_loop(None, MemoryStore(), DAYS, interval_seconds=0, start_delay=0))
    while calls < 3:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "RuntimeError" in caplog.text and "detalhe interno" not in caplog.text


def test_padroes_e_limites_da_configuracao():
    from pydantic import ValidationError

    settings = make_settings()
    assert (settings.DATA_RETENTION_DAYS, settings.RETENTION_INTERVAL_HOURS) == (30, 6.0)
    for bad in ({"DATA_RETENTION_DAYS": 0}, {"DATA_RETENTION_DAYS": 4000}, {"RETENTION_INTERVAL_HOURS": -1}):
        with pytest.raises(ValidationError):
            make_settings(**bad)


# --- script de cron -----------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "3651", "trinta", "30; DROP TABLE users"])
def test_script_recusa_prazo_invalido(value, capsys):
    assert script.main(["--days", value], env_file=None) == 2
    assert "Erro" in capsys.readouterr().err


@requires_db
def test_script_roda_com_o_usuario_da_api(seeded, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.delenv("DATA_RETENTION_DAYS", raising=False)
    assert script.main([], env_file=None) == 0
    assert capsys.readouterr().out == "Retenção de 30 dias: 3 sessões, 1 tokens e 1 chamadas removidos.\n"


# --- Contas excluídas (scripts/purge_deleted_accounts, com o usuário dono) -------------------------


@pytest.mark.parametrize("value", ["0", "366", "trinta"])
def test_script_de_contas_recusa_prazo_invalido(value, capsys):
    assert accounts_script.main(["--days", value], env_file=None) == 2
    assert "Erro" in capsys.readouterr().err


def test_script_de_contas_exige_o_usuario_dono(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_MIGRATION_URL", raising=False)
    assert accounts_script.main([], env_file=None) == 2
    assert "DATABASE_MIGRATION_URL" in capsys.readouterr().err


@requires_db
def test_script_de_contas_remove_so_as_excluidas_ha_mais_do_prazo(owner_engine, clean_db, monkeypatch, capsys):
    async def prepare() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        async with owner_engine.begin() as conn:
            old, recent, active = await _user(conn), await _user(conn), await _user(conn)
            await conn.execute(
                text("UPDATE users SET deleted_at = now() - make_interval(days => 31), status = 'DISABLED' WHERE id = :id"),
                {"id": old},
            )
            await conn.execute(
                text("UPDATE users SET deleted_at = now() - make_interval(days => 2), status = 'DISABLED' WHERE id = :id"),
                {"id": recent},
            )
        return old, recent, active

    async def remaining() -> set[uuid.UUID]:
        async with owner_engine.connect() as conn:
            return set((await conn.execute(text("SELECT id FROM users"))).scalars())

    old, recent, active = asyncio.run(prepare())
    monkeypatch.setenv("DATABASE_MIGRATION_URL", TEST_DATABASE_MIGRATION_URL)
    monkeypatch.delenv("ACCOUNT_DELETION_GRACE_DAYS", raising=False)
    assert accounts_script.main([], env_file=None) == 0
    assert capsys.readouterr().out == "Contas excluídas há mais de 30 dias: 1 removidas de vez.\n"
    assert asyncio.run(remaining()) == {recent, active}
