"""MFA (TOTP): cadastro, ativação, login em dois passos, anti-replay, tíquete, bloqueio, recuperação,
desativação, reset pelo script e entrada maliciosa. Ver docs/architecture.md."""

import asyncio
import hashlib
import types
import uuid

import jwt
import pytest
from sqlalchemy import text

from scripts.reset_mfa import reset_mfa
from src.module.auth import service as auth_service
from src.module.auth.model import UserRole
from src.module.auth.security import ACCESS_COOKIE, MFA_COOKIE
from src.module.auth.service import AuthContext
from src.util import totp
from src.util.email import MemoryEmailSender
from src.util.totp import code_at, hotp, step_at
from tests.auth_support import (
    access_cookie,
    active_user,
    cookie,
    csrf,
    last_email,
    login,
    outbox,
    token_from,
    user_id_of,
)
from tests.conftest import STRONG_PASSWORD, TEST_DATABASE_MIGRATION_URL, make_client, requires_db

NEW_PASSWORD = "girassol-azul-trem-noturno"
T0 = 1_900_000_000.0  # relógio fixo dos testes (passo de 30 s alinhado)


@pytest.fixture
def clock(monkeypatch):
    """Relógio do TOTP controlado pelo teste."""
    state = types.SimpleNamespace(now=T0)
    monkeypatch.setattr(totp, "_now", lambda: state.now)

    def advance(seconds: float = totp.PERIOD) -> None:
        state.now += seconds

    state.advance = advance
    return state


def code(secret: str, clock, offset: int = 0) -> str:
    return code_at(secret, step_at(clock.now) + offset)


async def setup_mfa(client) -> dict:
    response = await client.post("/auth/mfa/setup", json={"password": STRONG_PASSWORD}, headers=csrf(client))
    assert response.status_code == 200, response.text
    return response.json()


async def enable_mfa(client, clock) -> tuple[str, list[str]]:
    """Cadastra e ativa. Devolve o segredo e os códigos de recuperação. O relógio avança um passo."""
    secret = (await setup_mfa(client))["secret"]
    response = await client.post("/auth/mfa/enable", json={"code": code(secret, clock)}, headers=csrf(client))
    assert response.status_code == 200, response.text
    clock.advance()
    return secret, response.json()["recovery_codes"]


async def start_login(client, email: str):
    response = await login(client, email)
    assert response.status_code == 200, response.text
    assert response.json()["mfa_required"] is True
    return response


async def finish_login(client, **factor):
    return await client.post("/auth/login/mfa", json=factor)


def claims(client) -> dict:
    return jwt.decode(access_cookie(client), options={"verify_signature": False})


# --- TOTP (sem banco) -------------------------------------------------------------------------------

RFC6238_SHA1 = [  # RFC 6238, apêndice B: segredo ASCII "12345678901234567890", 8 dígitos
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]


@pytest.mark.parametrize(("timestamp", "expected"), RFC6238_SHA1)
def test_vetores_da_rfc_6238(timestamp, expected):
    assert hotp(b"12345678901234567890", step_at(timestamp), digits=8, digest=hashlib.sha1) == expected


def test_vetores_da_rfc_4226_com_6_digitos():
    expected = ["755224", "287082", "359152", "969429", "338314", "254676", "287922", "162583", "399871", "520489"]
    assert [hotp(b"12345678901234567890", counter) for counter in range(10)] == expected


def test_janela_de_mais_ou_menos_um_passo():
    secret = totp.new_secret()
    now = T0 + 10
    current = step_at(now)
    for offset in (-1, 0, 1):
        assert totp.matching_step(secret, code_at(secret, current + offset), now) == current + offset
    for offset in (-3, -2, 2, 3):
        assert totp.matching_step(secret, code_at(secret, current + offset), now) is None


def test_segredo_uri_e_codigos_de_recuperacao():
    secret = totp.new_secret()
    assert len(secret) == 32 and set(secret) <= set(totp.RECOVERY_ALPHABET)  # 160 bits em base32
    uri = totp.provisioning_uri(secret, "pessoa@exemplo.com.br")
    assert uri.startswith("otpauth://totp/Sinalume%3Apessoa%40exemplo.com.br?")
    assert f"secret={secret}" in uri and "digits=6" in uri and "period=30" in uri
    codes = totp.new_recovery_codes()
    assert len(set(codes)) == 10
    assert all(len(c) == 11 and c[5] == "-" and set(c.replace("-", "")) <= set(totp.RECOVERY_ALPHABET) for c in codes)


def test_rotas_de_admin_e_revisor_exigem_mfa():
    def check(*roles: UserRole):
        return require_role_dep(*roles)

    admin_sem = AuthContext(user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="ADMIN", mfa=False)
    admin_com = AuthContext(user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="ADMIN", mfa=True)
    revisor_sem = AuthContext(user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="REVIEWER", mfa=False)
    with pytest.raises(Exception) as exc:
        check(UserRole.ADMIN)(admin_sem)
    assert exc.value.status_code == 403 and "duas etapas" in exc.value.detail
    with pytest.raises(Exception):
        check(UserRole.REVIEWER, UserRole.ADMIN)(revisor_sem)
    assert check(UserRole.ADMIN)(admin_com) is admin_com
    # Rota aberta a USER: não exige MFA de ninguém.
    assert check(UserRole.USER, UserRole.ADMIN)(admin_sem) is admin_sem


def require_role_dep(*roles: UserRole):
    from src.deps import require_role

    return require_role(*roles).dependency


# --- Cadastro e ativação ----------------------------------------------------------------------------



@requires_db
async def test_setup_exige_senha_e_so_ativa_com_codigo_valido(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    wrong = await auth_client.post("/auth/mfa/setup", json={"password": "senha-errada-123"}, headers=csrf(auth_client))
    assert wrong.status_code == 400

    data = await setup_mfa(auth_client)
    assert set(data) == {"secret", "otpauth_uri", "qr"}
    assert len(data["qr"]) == len(data["qr"][0]) and set("".join(data["qr"])) <= {"0", "1"}
    status = (await auth_client.get("/auth/mfa")).json()
    assert status == {"enabled": False, "pending": True, "recovery_codes_left": 0}

    # Pendente não vale: o login continua sem o segundo passo.
    async with make_client(auth_app) as other:
        assert (await login(other, email)).json()["mfa_required"] is False

    bad = await auth_client.post("/auth/mfa/enable", json={"code": code(data["secret"], clock, 3)}, headers=csrf(auth_client))
    assert bad.status_code == 400
    assert (await auth_client.get("/auth/mfa")).json()["enabled"] is False

    ok = await auth_client.post("/auth/mfa/enable", json={"code": code(data["secret"], clock)}, headers=csrf(auth_client))
    assert ok.status_code == 200
    assert len(ok.json()["recovery_codes"]) == 10
    assert (await auth_client.get("/auth/mfa")).json() == {"enabled": True, "pending": False, "recovery_codes_left": 10}
    assert (await auth_client.get("/auth/me")).json()["mfa_enabled"] is True
    assert claims(auth_client)["mfa"] is True


@requires_db
async def test_ativar_revoga_as_outras_sessoes_e_avisa_sem_segredo(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    async with make_client(auth_app) as other:
        assert (await login(other, email)).status_code == 200
        secret, codes = await enable_mfa(auth_client, clock)
        assert (await other.get("/auth/me")).status_code == 401
    assert (await auth_client.get("/auth/me")).status_code == 200  # este aparelho recebeu sessão nova
    message = last_email(auth_app, "mfa_enabled", to=email)
    assert secret not in message.body and not any(c in message.body for c in codes)


@requires_db
async def test_setup_com_mfa_ativo_da_409_e_segredo_nunca_mais_sai(auth_client, auth_app, clock, owner_engine):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    again = await auth_client.post("/auth/mfa/setup", json={"password": STRONG_PASSWORD}, headers=csrf(auth_client))
    assert again.status_code == 409
    for path in ("/auth/mfa", "/auth/me", "/auth/sessions"):
        assert secret not in (await auth_client.get(path)).text
    user_id = await user_id_of(owner_engine, auth_app, email)
    async with owner_engine.connect() as conn:
        stored = (
            await conn.execute(text("SELECT secret_encrypted FROM auth_mfa WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()
    assert secret not in stored and auth_app.state.crypto.decrypt(stored) == secret  # Fernet


@requires_db
async def test_respostas_com_segredo_ou_codigos_sao_no_store(auth_client, auth_app, clock):
    await active_user(auth_client, auth_app)
    setup = await auth_client.post("/auth/mfa/setup", json={"password": STRONG_PASSWORD}, headers=csrf(auth_client))
    secret = setup.json()["secret"]
    enable = await auth_client.post("/auth/mfa/enable", json={"code": code(secret, clock)}, headers=csrf(auth_client))
    clock.advance()
    regen = await auth_client.post(
        "/auth/mfa/recovery-codes",
        json={"password": STRONG_PASSWORD, "code": code(secret, clock)},
        headers=csrf(auth_client),
    )
    for response in (setup, enable, regen):
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"


# --- Login em dois passos ---------------------------------------------------------------------------


@requires_db
async def test_login_em_dois_passos(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        first = await start_login(other, email)
        assert access_cookie(other) is None  # a senha sozinha não cria sessão
        assert cookie(other, MFA_COOKIE)
        set_cookie_header = ";".join(first.headers.get_list("set-cookie")).lower()
        assert "httponly" in set_cookie_header and "samesite=strict" in set_cookie_header
        assert (await other.get("/auth/me")).status_code == 401
        done = await finish_login(other, code=code(secret, clock))
        assert done.status_code == 200, done.text
        assert claims(other)["mfa"] is True
        assert (await other.get("/auth/me")).status_code == 200


@requires_db
async def test_senha_errada_nao_revela_mfa(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        response = await login(other, email, password="senha-errada-123")
        assert response.status_code == 401 and "mfa" not in response.text.lower()
        assert cookie(other, MFA_COOKIE) is None


@requires_db
async def test_replay_e_codigo_fora_da_janela(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as a, make_client(auth_app) as b:
        await start_login(a, email)
        used = code(secret, clock)
        assert (await finish_login(a, code=used)).status_code == 200
        await start_login(b, email)
        assert (await finish_login(b, code=used)).status_code == 401  # replay
        assert (await finish_login(b, code=code(secret, clock, -1))).status_code == 401  # passo anterior ao aceito
        assert (await finish_login(b, code=code(secret, clock, 2))).status_code == 401  # fora da janela
        assert (await finish_login(b, code=code(secret, clock, 1))).status_code == 200  # +1 passo vale


@requires_db
async def test_anti_replay_vale_para_a_janela_inteira(auth_client, auth_app, clock):
    """Aceito o passo +1, o código do passo atual (ainda na janela) não vale mais."""
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as a, make_client(auth_app) as b:
        await start_login(a, email)
        assert (await finish_login(a, code=code(secret, clock, 1))).status_code == 200
        await start_login(b, email)
        assert (await finish_login(b, code=code(secret, clock))).status_code == 401


@requires_db
async def test_mesmo_codigo_em_dois_logins_simultaneos_so_um_passa(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as a, make_client(auth_app) as b:
        await start_login(a, email)
        await start_login(b, email)
        value = code(secret, clock)
        results = await asyncio.gather(finish_login(a, code=value), finish_login(b, code=value))
    assert sorted(r.status_code for r in results) == [200, 401]


@requires_db
async def test_refresh_mantem_a_claim_mfa(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        assert (await finish_login(other, code=code(secret, clock))).status_code == 200
        assert (await other.post("/auth/refresh", headers=csrf(other))).status_code == 200
        assert claims(other)["mfa"] is True
    # Sem MFA, a claim é falsa.
    async with make_client(auth_app) as plain:
        await active_user(plain, auth_app)
        assert claims(plain)["mfa"] is False


# --- Tíquete do segundo passo -----------------------------------------------------------------------


@requires_db
async def test_tiquete_e_de_uso_unico(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        ticket = cookie(other, MFA_COOKIE)
        assert (await finish_login(other, code=code(secret, clock))).status_code == 200
        other.cookies.set(MFA_COOKIE, ticket, domain="testserver.local", path="/")
        reused = await finish_login(other, code=code(secret, clock, 1))
        assert reused.status_code == 401 and "expirou" in reused.json()["detail"]


@requires_db
async def test_tiquete_vencido_inexistente_ou_ausente(auth_client, auth_app, clock, monkeypatch):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        assert (await finish_login(other, code=code(secret, clock))).status_code == 401  # sem cookie
        other.cookies.set(MFA_COOKIE, "x" * 43, domain="testserver.local", path="/")
        assert (await finish_login(other, code=code(secret, clock))).status_code == 401  # inventado
        await start_login(other, email)
        real_time = auth_service.time.time
        monkeypatch.setattr(auth_service, "time", types.SimpleNamespace(time=lambda: real_time() + 301))
        assert (await finish_login(other, code=code(secret, clock))).status_code == 401  # vencido


@requires_db
async def test_cinco_codigos_errados_derrubam_o_tiquete(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        for _ in range(4):
            assert (await finish_login(other, code="000000")).status_code == 401
        assert (await finish_login(other, code="000000")).status_code in (401, 429)
        after = await finish_login(other, code=code(secret, clock))
        assert after.status_code in (401, 429) and access_cookie(other) is None


# --- Bloqueio progressivo ---------------------------------------------------------------------------


@requires_db
async def test_bloqueio_progressivo_do_mfa(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        for _ in range(5):
            await finish_login(other, code="000000")
        await start_login(other, email)
        locked = await finish_login(other, code=code(secret, clock))
        assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0


@requires_db
async def test_codigo_certo_zera_o_contador(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        for _ in range(4):
            assert (await finish_login(other, code="000000")).status_code == 401
        assert (await finish_login(other, code=code(secret, clock))).status_code == 200
        clock.advance()
        await start_login(other, email)
        for _ in range(4):
            assert (await finish_login(other, code="000000")).status_code == 401  # sem bloqueio: contador zerado


# --- Códigos de recuperação -------------------------------------------------------------------------


@requires_db
async def test_codigo_de_recuperacao_e_de_uso_unico(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    _, codes = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        typed = codes[0].replace("-", "").lower()  # sem hífen e em minúsculas também vale
        assert (await finish_login(other, recovery_code=typed)).status_code == 200
        await start_login(other, email)
        assert (await finish_login(other, recovery_code=codes[0])).status_code == 401
    assert (await auth_client.get("/auth/mfa")).json()["recovery_codes_left"] == 9


@requires_db
async def test_codigo_de_recuperacao_de_outra_conta_nao_vale(auth_client, auth_app, clock):
    await active_user(auth_client, auth_app)
    _, codes_a = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as b:
        email_b = await active_user(b, auth_app)
        await enable_mfa(b, clock)
        await start_login(b, email_b)
        assert (await finish_login(b, recovery_code=codes_a[0])).status_code == 401


@requires_db
async def test_regerar_codigos_exige_senha_e_codigo_e_invalida_os_antigos(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, old = await enable_mfa(auth_client, clock)
    url = "/auth/mfa/recovery-codes"
    only_password = await auth_client.post(url, json={"password": STRONG_PASSWORD}, headers=csrf(auth_client))
    assert only_password.status_code == 422
    wrong_password = await auth_client.post(
        url, json={"password": "senha-errada-123", "code": code(secret, clock)}, headers=csrf(auth_client)
    )
    assert wrong_password.status_code == 400
    response = await auth_client.post(
        url, json={"password": STRONG_PASSWORD, "recovery_code": old[1]}, headers=csrf(auth_client)
    )
    assert response.status_code == 200
    new = response.json()["recovery_codes"]
    assert not set(new) & set(old)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        assert (await finish_login(other, recovery_code=old[2])).status_code == 401
        assert (await finish_login(other, recovery_code=new[0])).status_code == 200


# --- Desativação, reset de senha e reset pelo script ------------------------------------------------


@requires_db
async def test_desativar_exige_senha_e_codigo_na_mesma_requisicao(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, codes = await enable_mfa(auth_client, clock)
    url = "/auth/mfa/disable"
    assert (await auth_client.post(url, json={"password": STRONG_PASSWORD}, headers=csrf(auth_client))).status_code == 422
    assert (await auth_client.post(url, json={"code": code(secret, clock)}, headers=csrf(auth_client))).status_code == 422
    bad_code = await auth_client.post(url, json={"password": STRONG_PASSWORD, "code": "000000"}, headers=csrf(auth_client))
    assert bad_code.status_code == 400
    async with make_client(auth_app) as other:
        await start_login(other, email)
        assert (await finish_login(other, code=code(secret, clock))).status_code == 200
        clock.advance()
        response = await auth_client.post(
            url, json={"password": STRONG_PASSWORD, "code": code(secret, clock)}, headers=csrf(auth_client)
        )
        assert response.status_code == 200
        assert (await other.get("/auth/me")).status_code == 401  # outras sessões caíram
    assert (await auth_client.get("/auth/mfa")).json()["enabled"] is False
    assert claims(auth_client)["mfa"] is False
    message = last_email(auth_app, "mfa_disabled", to=email)
    assert secret not in message.body
    async with make_client(auth_app) as again:
        assert (await login(again, email)).json()["mfa_required"] is False


# --- Ações sensíveis com o MFA ativo (docs/architecture.md) -------------------------------

SENSITIVE = [
    ("POST", "/auth/account/export", {"password": STRONG_PASSWORD}),
    ("POST", "/auth/password/change", {"current_password": STRONG_PASSWORD, "new_password": NEW_PASSWORD}),
    ("DELETE", "/auth/account", {"password": STRONG_PASSWORD}),
]


@requires_db
@pytest.mark.parametrize(("method", "url", "body"), SENSITIVE)
async def test_acao_sensivel_com_mfa_exige_o_segundo_fator(auth_client, auth_app, clock, method, url, body):
    await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)

    async def send(**factor):
        return await auth_client.request(method, url, json=body | factor, headers=csrf(auth_client))

    assert (await send()).status_code == 400  # só a senha não basta
    assert (await send(code="000000")).status_code == 400
    assert (await send(code=code(secret, clock), recovery_code="AAAAA-AAAAA")).status_code == 422  # os dois
    assert (await send(code=code(secret, clock))).status_code == 200


@requires_db
async def test_exportar_com_mfa_aceita_codigo_de_recuperacao_uma_vez(auth_client, auth_app, clock):
    await active_user(auth_client, auth_app)
    _, codes = await enable_mfa(auth_client, clock)
    url = "/auth/account/export"
    first = await auth_client.post(
        url, json={"password": STRONG_PASSWORD, "recovery_code": codes[0]}, headers=csrf(auth_client)
    )
    assert first.status_code == 200
    again = await auth_client.post(
        url, json={"password": STRONG_PASSWORD, "recovery_code": codes[0]}, headers=csrf(auth_client)
    )
    assert again.status_code == 400


@requires_db
async def test_exportar_com_mfa_codigo_errado_bloqueia_progressivamente(auth_client, auth_app, clock):
    await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    url = "/auth/account/export"
    for _ in range(5):
        wrong = await auth_client.post(
            url, json={"password": STRONG_PASSWORD, "code": "000000"}, headers=csrf(auth_client)
        )
        assert wrong.status_code == 400
    locked = await auth_client.post(
        url, json={"password": STRONG_PASSWORD, "code": code(secret, clock)}, headers=csrf(auth_client)
    )
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0


@requires_db
async def test_reset_de_senha_mantem_o_mfa(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    await enable_mfa(auth_client, clock)
    await auth_client.post("/auth/password/forgot", json={"email": email})
    token = token_from(last_email(auth_app, "reset_password", to=email))
    new_password = NEW_PASSWORD
    assert (await auth_client.post("/auth/password/reset", json={"token": token, "new_password": new_password})).status_code == 200
    async with make_client(auth_app) as other:
        response = await login(other, email, password=new_password)
        assert response.json()["mfa_required"] is True


@requires_db
async def test_reset_mfa_pelo_script_remove_revoga_audita_e_avisa(auth_client, auth_app, clock, owner_engine):
    email = await active_user(auth_client, auth_app)
    secret, codes = await enable_mfa(auth_client, clock)
    settings = auth_app.state.settings
    config = {
        "DATABASE_MIGRATION_URL": TEST_DATABASE_MIGRATION_URL,
        "HMAC_SECRET_KEY": settings.HMAC_SECRET_KEY.get_secret_value(),
        "FERNET_KEYS": settings.FERNET_KEYS.get_secret_value(),
        "APP_PUBLIC_URL": settings.APP_PUBLIC_URL,
    }
    sender = MemoryEmailSender()
    with pytest.raises(Exception, match="confirmação"):
        await reset_mfa(config, lambda _: "não", sender, email=email)
    assert await reset_mfa(config, lambda _: "RESETAR", sender, email=email) == "reset"
    assert await reset_mfa(config, lambda _: "RESETAR", sender, email=email) == "unchanged"
    user_id = await user_id_of(owner_engine, auth_app, email)
    async with owner_engine.connect() as conn:
        left = (await conn.execute(text("SELECT count(*) FROM auth_mfa WHERE user_id = :u"), {"u": user_id})).scalar()
        codes_left = (
            await conn.execute(text("SELECT count(*) FROM auth_mfa_recovery_codes WHERE user_id = :u"), {"u": user_id})
        ).scalar()
        active = (
            await conn.execute(
                text("SELECT count(*) FROM auth_sessions WHERE user_id = :u AND revoked_at IS NULL"), {"u": user_id}
            )
        ).scalar()
        audited = (
            await conn.execute(
                text("SELECT count(*) FROM audit_events WHERE user_id = :u AND action = 'mfa_reset_by_admin'"),
                {"u": user_id},
            )
        ).scalar()
    assert (left, codes_left, active, audited) == (0, 0, 0, 1)
    assert [m.kind for m in sender.outbox] == ["mfa_reset"] and sender.outbox[0].to == email
    assert secret not in sender.outbox[0].body and not any(c in sender.outbox[0].body for c in codes)


# --- IDOR e RLS -------------------------------------------------------------------------------------


@requires_db
async def test_usuario_nao_le_nem_consome_mfa_de_outro(auth_client, auth_app, clock, app_engine, owner_engine):
    email_a = await active_user(auth_client, auth_app)
    _, codes_a = await enable_mfa(auth_client, clock)
    user_a = await user_id_of(owner_engine, auth_app, email_a)
    async with make_client(auth_app) as b:
        email_b = await active_user(b, auth_app)
        user_b = await user_id_of(owner_engine, auth_app, email_b)
        assert (await b.get("/auth/mfa")).json()["enabled"] is False  # vê só o próprio estado
    crypto = auth_app.state.crypto
    code_hmac = crypto.recovery_code_hmac(user_a, codes_a[0].replace("-", ""))
    async with app_engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_b)})
        assert (await conn.execute(text("SELECT count(*) FROM auth_mfa"))).scalar() == 0
        assert (await conn.execute(text("SELECT count(*) FROM auth_mfa_recovery_codes"))).scalar() == 0
        consumed = (
            await conn.execute(text("SELECT public.auth_consume_recovery_code(:h)"), {"h": code_hmac})
        ).scalar()
        assert consumed is False
        deleted = await conn.execute(text("DELETE FROM auth_mfa WHERE user_id = :a"), {"a": user_a})
        assert deleted.rowcount == 0
    async with app_engine.connect() as conn:  # sem contexto, a função recusa
        with pytest.raises(Exception, match="sem usuário no contexto"):
            await conn.execute(text("SELECT public.auth_consume_recovery_code(:h)"), {"h": code_hmac})


# --- Entrada maliciosa ------------------------------------------------------------------------------

MALICIOUS_FACTORS = [
    {"code": "12345"},
    {"code": "1234567"},
    {"code": "12345a"},
    {"code": " 123456"},
    {"code": "123456\n"},
    {"code": "١٢٣٤٥٦"},  # dígitos arábicos
    {"code": "１２３４５６"},  # dígitos de largura total
    {"code": "' OR 1=1"},
    {"code": 123456},
    {"code": None, "recovery_code": None},
    {},
    {"code": "123456", "recovery_code": "ABCDE-FGHIJ"},
    {"recovery_code": "../../etc/passwd"},
    {"recovery_code": "ABCDE-FGHI1"},
    {"recovery_code": "ABCDE--FGHIJ"},
    {"recovery_code": "<script>x</script>"},
    {"code": "123456", "extra": "x"},
    {"code": "123456", "user_id": "00000000-0000-4000-8000-000000000001"},
]


@requires_db
@pytest.mark.parametrize("payload", MALICIOUS_FACTORS)
async def test_entrada_maliciosa_nos_campos_de_codigo(auth_client, auth_app, clock, payload):
    email = await active_user(auth_client, auth_app)
    await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        response = await finish_login(other, **payload)
        assert response.status_code == 422, response.text
        assert "<script>" not in response.text and "passwd" not in response.text
    for url, extra in (
        ("/auth/mfa/disable", {"password": STRONG_PASSWORD}),
        ("/auth/mfa/recovery-codes", {"password": STRONG_PASSWORD}),
    ):
        response = await auth_client.post(url, json={**extra, **payload}, headers=csrf(auth_client))
        assert response.status_code == 422, (url, response.text)


@requires_db
@pytest.mark.parametrize("value", ["12345", "abcdef", "1234567", "", None])
async def test_enable_recusa_codigo_malformado(auth_client, auth_app, value):
    await active_user(auth_client, auth_app)
    await setup_mfa(auth_client)
    response = await auth_client.post("/auth/mfa/enable", json={"code": value}, headers=csrf(auth_client))
    assert response.status_code == 422


@requires_db
async def test_rotas_do_mfa_exigem_login_e_csrf(auth_client, auth_app):
    async with make_client(auth_app) as anon:
        assert (await anon.get("/auth/mfa")).status_code == 401
        assert (await anon.post("/auth/mfa/setup", json={"password": STRONG_PASSWORD})).status_code == 401
    await active_user(auth_client, auth_app)
    for url, body in (
        ("/auth/mfa/setup", {"password": STRONG_PASSWORD}),
        ("/auth/mfa/enable", {"code": "123456"}),
        ("/auth/mfa/disable", {"password": STRONG_PASSWORD, "code": "123456"}),
        ("/auth/mfa/recovery-codes", {"password": STRONG_PASSWORD, "code": "123456"}),
    ):
        assert (await auth_client.post(url, json=body)).status_code == 403, url


@requires_db
async def test_login_mfa_exige_origem_conhecida(auth_client, auth_app, clock):
    email = await active_user(auth_client, auth_app)
    secret, _ = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        response = await other.post(
            "/auth/login/mfa", json={"code": code(secret, clock)}, headers={"Origin": "https://evil.example"}
        )
        assert response.status_code == 403


@requires_db
async def test_jwt_sem_claim_mfa_ou_nao_booleana_da_401(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    original = jwt.decode(access_cookie(auth_client), options={"verify_signature": False})
    secret = auth_app.state.settings.JWT_SECRET_KEY.get_secret_value()
    for broken in ({k: v for k, v in original.items() if k != "mfa"}, {**original, "mfa": "true"}, {**original, "mfa": 1}):
        async with make_client(auth_app) as other:
            other.cookies.set(ACCESS_COOKIE, jwt.encode(broken, secret, algorithm="HS256"), domain="testserver.local")
            assert (await other.get("/auth/me")).status_code == 401


@requires_db
async def test_eventos_de_auditoria_do_mfa(auth_client, auth_app, clock, owner_engine):
    email = await active_user(auth_client, auth_app)
    secret, codes = await enable_mfa(auth_client, clock)
    async with make_client(auth_app) as other:
        await start_login(other, email)
        await finish_login(other, code="000000")
        await finish_login(other, recovery_code=codes[0])
    user_id = await user_id_of(owner_engine, auth_app, email)
    async with owner_engine.connect() as conn:
        actions = set(
            (
                await conn.execute(text("SELECT action FROM audit_events WHERE user_id = :u"), {"u": user_id})
            ).scalars()
        )
    assert {"mfa_setup_started", "mfa_enabled", "login_mfa_required", "mfa_failed", "mfa_recovery_used"} <= actions
    assert len(outbox(auth_app)) >= 1
