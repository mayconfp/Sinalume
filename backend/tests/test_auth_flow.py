"""Fluxos do auth/ contra o Postgres (sinalume_test) e o app completo (ver docs/architecture.md)."""

import asyncio
import os
import statistics
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.kv import MemoryStore
from src.module.auth.security import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE, LoginThrottle
from src.module.auth.service import FORGOT_ACCEPTED, INVALID_LOGIN, REGISTER_ACCEPTED, purge_deleted_accounts
from tests.auth_support import (
    access_cookie,
    active_user,
    csrf,
    last_email,
    login,
    outbox,
    refresh_cookie,
    register,
    set_cookie,
    token_from,
    unique_email,
    user_id_of,
    verify,
)
from tests.conftest import STRONG_PASSWORD, TEST_ORIGIN, make_client, requires_db

pytestmark = requires_db

NEW_PASSWORD = "girassol-azul-trem-noturno"


async def _scalar(engine, sql: str, **params):
    async with engine.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar()


def _copy_cookies(source: httpx.AsyncClient, target: httpx.AsyncClient) -> None:
    for item in source.cookies.jar:
        target.cookies.set(item.name, item.value, domain=item.domain, path=item.path)


# --- Cadastro -------------------------------------------------------------------------------------


async def test_cadastro_cria_pendente_e_envia_verificacao(auth_client, auth_app, owner_engine):
    email = unique_email()
    response = await register(auth_client, email)
    assert response.status_code == 202
    assert response.json() == {"detail": REGISTER_ACCEPTED}
    assert "set-cookie" not in response.headers
    assert last_email(auth_app, "verify_email", to=email).body.count("#token=") == 1
    user_id = await user_id_of(owner_engine, auth_app, email)
    status = await _scalar(owner_engine, "SELECT status FROM users WHERE id = :id", id=user_id)
    role = await _scalar(owner_engine, "SELECT role FROM users WHERE id = :id", id=user_id)
    assert (status, role) == ("PENDING_VERIFICATION", "USER")
    # E-mail cifrado em repouso: o valor no banco não contém o e-mail em claro.
    stored = await _scalar(owner_engine, "SELECT email_encrypted FROM users WHERE id = :id", id=user_id)
    assert email not in stored


async def test_cadastro_repetido_mesma_resposta_e_aviso_ao_dono(auth_client, auth_app, owner_engine):
    email = unique_email()
    first = await register(auth_client, email)
    second = await register(auth_client, email, password="outra-senha-bem-longa-mesmo")
    assert first.status_code == second.status_code == 202
    assert first.content == second.content
    assert last_email(auth_app, "register_existing", to=email)
    assert await _scalar(owner_engine, "SELECT count(*) FROM users") == 1


def _comparable_headers(response: httpx.Response) -> dict[str, str]:
    ignored = {"x-request-id", "content-security-policy", "date"}
    return {key: value for key, value in response.headers.items() if key not in ignored}


# Anti-enumeração por tempo (docs/adr/010-respostas-de-auth-em-tempo-constante.md): o tempo mínimo de teste domina o tempo
# de resposta, então o ruído da máquina (e do runner do CI) fica pequeno perto dele.
TIMING_MIN_MS = 300
TIMING = pytest.mark.parametrize("auth_settings_overrides", [{"AUTH_MIN_RESPONSE_MS": TIMING_MIN_MS}])
# O relógio do event loop pode disparar a espera até uma resolução de clock antes (~16 ms no Windows).
CLOCK_SLACK = 0.03


async def _timed_rounds(
    calls: dict[str, Callable[[], Awaitable[httpx.Response]]],
    rounds: int = 12,
    between: Callable[[], Awaitable[None]] | None = None,
) -> tuple[dict[str, list[float]], dict[str, httpx.Response]]:
    """Chamadas intercaladas (o ruído afeta os dois lados igual), depois de um aquecimento."""
    for call in calls.values():
        await call()
    durations: dict[str, list[float]] = {kind: [] for kind in calls}
    last: dict[str, httpx.Response] = {}
    for _ in range(rounds):
        if between is not None:
            await between()
        for kind, call in calls.items():
            started = time.perf_counter()
            last[kind] = await call()
            durations[kind].append(time.perf_counter() - started)
    return durations, last


def _assert_same_time(name: str, durations: dict[str, list[float]], tolerance: float) -> None:
    medians = {kind: statistics.median(values) for kind, values in durations.items()}
    print(f"{name}: " + ", ".join(f"{kind}={value * 1000:.1f} ms" for kind, value in medians.items()))
    low, high = min(medians.values()), max(medians.values())
    assert (high - low) / high < tolerance, medians


@TIMING
async def test_cadastro_existente_ou_novo_tem_mesma_resposta_e_mesmo_tempo(auth_client, auth_app):
    """O e-mail existente é detectado pela função auth_lookup_by_email (sem SELECT em email_hmac)
    e os dois caminhos respondem igual, depois do tempo mínimo."""
    existing = unique_email("existente")
    assert (await register(auth_client, existing)).status_code == 202
    durations, last = await _timed_rounds(
        {"novo": lambda: register(auth_client, unique_email()), "existente": lambda: register(auth_client, existing)}
    )
    new, old = last["novo"], last["existente"]
    assert new.status_code == old.status_code == 202
    assert new.content == old.content
    assert _comparable_headers(new) == _comparable_headers(old)
    assert min(min(values) for values in durations.values()) >= TIMING_MIN_MS / 1000 - CLOCK_SLACK
    _assert_same_time("cadastro", durations, 0.10)


@TIMING
async def test_esqueci_a_senha_existente_ou_nao_no_mesmo_tempo(auth_client, auth_app):
    """Sem o tempo mínimo, o e-mail inexistente respondia logo depois da consulta (~10 ms)."""
    email = await active_user(auth_client, auth_app)

    def forgot(address: str) -> Awaitable[httpx.Response]:
        return auth_client.post("/auth/password/forgot", json={"email": address})

    durations, last = await _timed_rounds(
        {"existente": lambda: forgot(email), "inexistente": lambda: forgot(unique_email("ninguem"))}
    )
    assert last["existente"].status_code == last["inexistente"].status_code == 202
    assert last["existente"].content == last["inexistente"].content
    assert _comparable_headers(last["existente"]) == _comparable_headers(last["inexistente"])
    assert min(min(values) for values in durations.values()) >= TIMING_MIN_MS / 1000 - CLOCK_SLACK
    _assert_same_time("esqueci a senha", durations, 0.10)


async def test_login_inexistente_ou_senha_errada_no_mesmo_tempo(auth_client, auth_app):
    """O login não usa o tempo mínimo: o e-mail inexistente passa pelo Argon2 com um hash fictício,
    então os dois caminhos fazem o mesmo trabalho caro."""
    email = await active_user(auth_client, auth_app)
    durations, last = await _timed_rounds(
        {
            "inexistente": lambda: login(auth_client, unique_email("ninguem"), password="senha-errada-mas-longa"),
            "senha errada": lambda: login(auth_client, email, password="senha-errada-mas-longa"),
        },
        # Zera o bloqueio por e-mail e por IP: o teste mede o tempo, não o bloqueio.
        between=auth_app.state.kv.reset,
    )
    assert last["inexistente"].status_code == last["senha errada"].status_code == 401
    assert last["inexistente"].content == last["senha errada"].content
    # Sem o tempo mínimo, o Argon2 (~100 ms) domina e o ruído pesa mais: tolerância maior.
    _assert_same_time("login", durations, 0.25)


async def test_cadastro_com_role_no_corpo_da_422(auth_client, owner_engine):
    response = await register(auth_client, unique_email(), role="ADMIN")
    assert response.status_code == 422
    assert await _scalar(owner_engine, "SELECT count(*) FROM users") == 0


async def test_cadastro_exige_termos_e_maioridade(auth_client):
    body = {"email": unique_email(), "password": STRONG_PASSWORD, "accept_terms": False, "adult_declaration": True}
    assert (await auth_client.post("/auth/register", json=body)).status_code == 422
    body.update(accept_terms=True, adult_declaration=False)
    assert (await auth_client.post("/auth/register", json=body)).status_code == 422


@pytest.mark.parametrize("password", ["curta", "x" * 129, "senha\x00comnulo-longa"])
async def test_cadastro_recusa_senha_fora_da_politica(auth_client, password):
    assert (await register(auth_client, unique_email(), password=password)).status_code == 422


async def test_cadastro_recusa_senha_comum_e_igual_ao_email(auth_client):
    # Senha comum conhecida (padrão de teclado), não é segredo.
    response = await register(auth_client, unique_email(), password="1qaz2wsx3edc")  # gitleaks:allow
    assert response.status_code == 400
    email = unique_email()
    response = await register(auth_client, email, password=email.upper())
    assert response.status_code == 400
    assert email not in response.text


# --- Verificação de e-mail ------------------------------------------------------------------------


async def test_verificacao_ativa_e_token_nao_pode_ser_reusado(auth_client, auth_app, owner_engine):
    email = unique_email()
    await register(auth_client, email)
    token = token_from(last_email(auth_app, "verify_email", to=email))
    assert (await auth_client.post("/auth/verify-email", json={"token": token})).status_code == 200
    user_id = await user_id_of(owner_engine, auth_app, email)
    assert await _scalar(owner_engine, "SELECT status FROM users WHERE id = :id", id=user_id) == "ACTIVE"
    assert (await auth_client.post("/auth/verify-email", json={"token": token})).status_code == 400


async def test_verificacao_expirada_falha(auth_client, auth_app, owner_engine):
    email = unique_email()
    await register(auth_client, email)
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE auth_one_time_tokens SET expires_at = now() - interval '1 second'"))
    response = await verify(auth_client, auth_app, email)
    assert response.status_code == 400


# --- Login ----------------------------------------------------------------------------------------


def _set_cookie_headers(response: httpx.Response) -> dict[str, str]:
    return {header.split("=", 1)[0]: header for header in response.headers.get_list("set-cookie")}


async def test_login_define_os_tres_cookies_com_atributos(auth_client, auth_app):
    email = unique_email()
    await register(auth_client, email)
    await verify(auth_client, auth_app, email)
    response = await login(auth_client, email)
    assert response.status_code == 200
    cookies = _set_cookie_headers(response)
    assert set(cookies) == {ACCESS_COOKIE, REFRESH_COOKIE, CSRF_COOKIE}
    for name, header in cookies.items():
        lowered = header.lower()
        assert "; secure" in lowered and "samesite=strict" in lowered, name
        assert "domain=" not in lowered, name  # __Host- exige sem Domain
    assert "httponly" in cookies[ACCESS_COOKIE].lower() and "path=/;" in cookies[ACCESS_COOKIE].lower() + ";"
    assert "httponly" in cookies[REFRESH_COOKIE].lower() and "path=/auth" in cookies[REFRESH_COOKIE].lower()
    assert "httponly" not in cookies[CSRF_COOKIE].lower()  # o front lê para mandar no header


async def test_login_mesma_resposta_para_inexistente_senha_errada_e_nao_verificado(auth_client, auth_app):
    verified = await active_user(auth_client, auth_app)
    pending = unique_email()
    await register(auth_client, pending)
    responses = [
        await login(auth_client, unique_email("ninguem")),
        await login(auth_client, verified, password="senha-errada-mas-longa"),
        await login(auth_client, pending),
    ]
    assert {response.status_code for response in responses} == {401}
    assert {response.content for response in responses} == {responses[0].content}
    assert responses[0].json() == {"detail": INVALID_LOGIN}
    assert all("set-cookie" not in response.headers for response in responses)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("//evil.com", "/"), ("https://evil.com", "/"), ("/\\evil.com", "/"), ("/painel?x=1", "/painel?x=1"),
     ("javascript:alert(1)", "/"), ("/ok\r\nSet-Cookie: x=1", "/")],
)
async def test_next_so_aceita_caminho_interno(auth_client, auth_app, value, expected):
    email = await active_user(auth_client, auth_app)
    response = await login(auth_client, email, next=value)
    assert response.status_code == 200
    assert response.json()["next"] == expected


# --- Refresh --------------------------------------------------------------------------------------


async def test_refresh_gira_o_token_e_o_antigo_deixa_de_valer(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    old = refresh_cookie(auth_client)
    response = await auth_client.post("/auth/refresh", headers=csrf(auth_client))
    assert response.status_code == 200
    assert refresh_cookie(auth_client) not in (None, old)
    async with make_client(auth_app) as other:
        _copy_cookies(auth_client, other)
        set_cookie(other, REFRESH_COOKIE, old, path="/auth")
        assert (await other.post("/auth/refresh", headers=csrf(other))).status_code == 401


async def test_reuso_de_refresh_revoga_a_familia_inteira(auth_client, auth_app, owner_engine):
    await active_user(auth_client, auth_app)
    stolen = refresh_cookie(auth_client)
    assert (await auth_client.post("/auth/refresh", headers=csrf(auth_client))).status_code == 200
    async with make_client(auth_app) as attacker:
        _copy_cookies(auth_client, attacker)
        set_cookie(attacker, REFRESH_COOKIE, stolen, path="/auth")
        assert (await attacker.post("/auth/refresh", headers=csrf(attacker))).status_code == 401
    # O token mais novo (do dono) também morreu, e o access token caiu na hora (denylist).
    assert (await auth_client.post("/auth/refresh", headers=csrf(auth_client))).status_code == 401
    assert (await auth_client.get("/auth/me")).status_code == 401
    reasons = await _scalar(owner_engine, "SELECT array_agg(DISTINCT revoke_reason) FROM auth_sessions")
    assert reasons == ["reuse_detected"]
    assert await _scalar(owner_engine, "SELECT count(*) FROM audit_events WHERE action = 'refresh_reuse_detected'") == 1


async def test_dois_refresh_simultaneos_no_maximo_um_passa_e_a_familia_cai(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    async with make_client(auth_app) as twin:
        _copy_cookies(auth_client, twin)
        first, second = await asyncio.gather(
            auth_client.post("/auth/refresh", headers=csrf(auth_client)),
            twin.post("/auth/refresh", headers=csrf(twin)),
        )
    statuses = sorted([first.status_code, second.status_code])
    assert statuses in ([200, 401], [401, 401])
    winner = auth_client if first.status_code == 200 else None
    if winner is not None:
        assert (await winner.post("/auth/refresh", headers=csrf(winner))).status_code == 401


async def test_refresh_sem_cookie_ou_inexistente_da_401(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    headers = csrf(auth_client)
    set_cookie(auth_client, REFRESH_COOKIE, "A" * 43, path="/auth")
    assert (await auth_client.post("/auth/refresh", headers=headers)).status_code == 401


async def test_refresh_exige_csrf(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    old = refresh_cookie(auth_client)
    assert (await auth_client.post("/auth/refresh")).status_code == 403
    assert (await auth_client.post("/auth/refresh", headers={"X-CSRF-Token": "x" * 40})).status_code == 403
    assert refresh_cookie(auth_client) == old  # nada girou


# --- Logout ---------------------------------------------------------------------------------------


async def test_logout_revoga_e_o_access_antigo_da_401_na_hora(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    access = access_cookie(auth_client)
    refresh = refresh_cookie(auth_client)
    response = await auth_client.post("/auth/logout", headers=csrf(auth_client))
    assert response.status_code == 200
    async with make_client(auth_app) as replay:
        set_cookie(replay, ACCESS_COOKIE, access)
        assert (await replay.get("/auth/me")).status_code == 401
        set_cookie(replay, REFRESH_COOKIE, refresh, path="/auth")
        set_cookie(replay, CSRF_COOKIE, "a.b")
        assert (await replay.post("/auth/refresh", headers={"X-CSRF-Token": "a.b"})).status_code in (401, 403)


async def test_logout_all_derruba_todos_os_aparelhos(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    async with make_client(auth_app) as phone:
        assert (await login(phone, email)).status_code == 200
        assert (await auth_client.post("/auth/logout-all", headers=csrf(auth_client))).status_code == 200
        assert (await phone.get("/auth/me")).status_code == 401
        assert (await phone.post("/auth/refresh", headers=csrf(phone))).status_code == 401


# --- Força bruta ----------------------------------------------------------------------------------


async def test_cinco_falhas_bloqueiam_com_429_e_retry_after(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    async with make_client(auth_app) as attacker:
        for _ in range(5):
            assert (await login(attacker, email, password="tentativa-errada-123")).status_code == 401
        blocked = await login(attacker, email)  # nem a senha certa passa durante o bloqueio
        assert blocked.status_code == 429
        assert 1 <= int(blocked.headers["retry-after"]) <= 60
        assert email not in blocked.text


async def test_bloqueio_vale_para_email_inexistente(auth_client):
    ghost = unique_email("fantasma")
    for _ in range(5):
        assert (await login(auth_client, ghost, password="qualquer-coisa-longa")).status_code == 401
    assert (await login(auth_client, ghost, password="qualquer-coisa-longa")).status_code == 429


async def test_login_certo_zera_o_contador(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    for _ in range(2):
        for _ in range(4):
            assert (await login(auth_client, email, password="tentativa-errada-123")).status_code == 401
        assert (await login(auth_client, email)).status_code == 200


async def test_bloqueio_dobra_ate_uma_hora(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("src.core.kv.time.monotonic", lambda: clock[0])
    throttle = LoginThrottle(MemoryStore())
    for _ in range(5):
        await throttle.failure("email-a", "10.0.0.1")
    assert await throttle.retry_after("email-a", "10.0.0.9") == 60
    expected = 60
    for _ in range(8):
        clock[0] += expected + 1
        await throttle.failure("email-a", "10.0.0.1")
        expected = min(expected * 2, 3600)
        assert await throttle.retry_after("email-a", "10.0.0.9") == expected
    assert expected == 3600


async def test_bloqueio_por_ip_com_emails_diferentes():
    throttle = LoginThrottle(MemoryStore())
    for attempt in range(30):
        await throttle.failure(f"email-{attempt}", "10.0.0.2")
    assert await throttle.retry_after("email-novo", "10.0.0.2") == 15 * 60
    assert await throttle.retry_after("email-novo", "10.0.0.3") is None


@pytest.mark.parametrize("auth_settings_overrides", [{"AUTH_LOGIN_RATE_LIMIT": "3/minute"}])
async def test_limite_por_rota_no_login(auth_client):
    statuses = [(await login(auth_client, unique_email())).status_code for _ in range(4)]
    assert statuses == [401, 401, 401, 429]


# --- Esqueci a senha ------------------------------------------------------------------------------


async def test_esqueci_a_senha_mesma_resposta_exista_ou_nao(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    known = await auth_client.post("/auth/password/forgot", json={"email": email})
    unknown = await auth_client.post("/auth/password/forgot", json={"email": unique_email("ninguem")})
    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content
    assert known.json() == {"detail": FORGOT_ACCEPTED}
    assert [message.to for message in outbox(auth_app) if message.kind == "reset_password"] == [email]


async def test_reset_de_uso_unico_revoga_sessoes_e_troca_a_senha(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    await auth_client.post("/auth/password/forgot", json={"email": email})
    token = token_from(last_email(auth_app, "reset_password", to=email))
    async with make_client(auth_app) as anon:
        response = await anon.post("/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD})
        assert response.status_code == 200
        reused = await anon.post("/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD + "x"})
        assert reused.status_code == 400
        assert (await login(anon, email)).status_code == 401
        assert (await login(anon, email, password=NEW_PASSWORD)).status_code == 200
    assert (await auth_client.get("/auth/me")).status_code == 401  # sessão antiga caiu na hora
    assert last_email(auth_app, "password_changed", to=email)


async def test_reset_expira_em_15_minutos(auth_client, auth_app, owner_engine):
    email = await active_user(auth_client, auth_app)
    await auth_client.post("/auth/password/forgot", json={"email": email})
    token = token_from(last_email(auth_app, "reset_password", to=email))
    lifetime = await _scalar(
        owner_engine,
        "SELECT extract(epoch FROM expires_at - created_at) FROM auth_one_time_tokens WHERE purpose = 'RESET_PASSWORD'",
    )
    assert 899 <= float(lifetime) <= 901
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE auth_one_time_tokens SET expires_at = now() - interval '1 second'"))
    response = await auth_client.post("/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD})
    assert response.status_code == 400


async def test_novo_pedido_de_reset_invalida_o_anterior(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    await auth_client.post("/auth/password/forgot", json={"email": email})
    first = token_from(last_email(auth_app, "reset_password", to=email))
    await auth_client.post("/auth/password/forgot", json={"email": email})
    response = await auth_client.post("/auth/password/reset", json={"token": first, "new_password": NEW_PASSWORD})
    assert response.status_code == 400


async def test_troca_de_senha_exige_a_atual_e_revoga_os_outros_aparelhos(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    async with make_client(auth_app) as phone:
        assert (await login(phone, email)).status_code == 200
        wrong = await auth_client.post(
            "/auth/password/change",
            json={"current_password": "nao-e-a-senha-atual", "new_password": NEW_PASSWORD},
            headers=csrf(auth_client),
        )
        assert wrong.status_code == 400
        ok = await auth_client.post(
            "/auth/password/change",
            json={"current_password": STRONG_PASSWORD, "new_password": NEW_PASSWORD},
            headers=csrf(auth_client),
        )
        assert ok.status_code == 200
        assert (await phone.get("/auth/me")).status_code == 401
    assert (await auth_client.get("/auth/me")).status_code == 200  # este aparelho ganhou sessão nova


# --- IDOR -----------------------------------------------------------------------------------------


async def test_usuario_nao_lista_nem_revoga_sessao_de_outro(auth_app, owner_engine):
    async with make_client(auth_app) as alice, make_client(auth_app) as bob:
        await active_user(alice, auth_app)
        bob_email = await active_user(bob, auth_app)
        bob_sessions = (await bob.get("/auth/sessions")).json()
        alice_sessions = (await alice.get("/auth/sessions")).json()
        assert {item["id"] for item in alice_sessions}.isdisjoint({item["id"] for item in bob_sessions})
        response = await alice.delete(f"/auth/sessions/{bob_sessions[0]['id']}", headers=csrf(alice))
        assert response.status_code == 404
        assert (await bob.get("/auth/me")).status_code == 200
        missing = await alice.delete(
            "/auth/sessions/00000000-0000-4000-8000-000000000000", headers=csrf(alice)
        )
        assert missing.status_code == 404 and missing.content == response.content
        assert (await alice.delete("/auth/sessions/1", headers=csrf(alice))).status_code == 422
    bob_id = await user_id_of(owner_engine, auth_app, bob_email)
    assert await _scalar(owner_engine, "SELECT count(*) FROM auth_sessions WHERE user_id = :id AND revoked_at IS NULL",
                         id=bob_id) == 1


async def test_revogar_a_propria_sessao_por_id(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    async with make_client(auth_app) as phone:
        await login(phone, email)
        sessions = (await auth_client.get("/auth/sessions")).json()
        other = next(item for item in sessions if not item["current"])
        assert (await auth_client.delete(f"/auth/sessions/{other['id']}", headers=csrf(auth_client))).status_code == 200
        assert (await phone.get("/auth/me")).status_code == 401
    assert (await auth_client.get("/auth/me")).status_code == 200


# --- Tokens inválidos -----------------------------------------------------------------------------


def _claims(**overrides):
    now = datetime.now(UTC)
    claims = {
        "iss": "sinalume-api", "aud": "sinalume-app", "sub": "00000000-0000-4000-8000-000000000001",
        "sid": "00000000-0000-4000-8000-000000000002", "jti": "j", "role": "USER", "mfa": False,
        "iat": int(now.timestamp()), "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    claims.update(overrides)
    return claims


async def test_access_token_valido_e_aceito_no_controle(auth_client, auth_app):
    """Controle positivo: os casos abaixo falham pelo motivo testado, não por outro."""
    await active_user(auth_client, auth_app)
    claims = jwt.decode(access_cookie(auth_client), options={"verify_signature": False})
    secret = auth_app.state.settings.JWT_SECRET_KEY.get_secret_value()
    async with make_client(auth_app) as other:
        set_cookie(other, ACCESS_COOKIE, jwt.encode(claims, secret, algorithm="HS256"))
        assert (await other.get("/auth/me")).status_code == 200


@pytest.mark.parametrize(
    "case", ["assinatura_errada", "alg_none", "alg_hs512", "aud_errado", "iss_errado", "expirado", "sem_sid", "lixo"]
)
async def test_jwt_invalido_da_401(auth_client, auth_app, case):
    secret = auth_app.state.settings.JWT_SECRET_KEY.get_secret_value()
    tokens = {
        "assinatura_errada": jwt.encode(_claims(), "outra-chave-qualquer-com-32-bytes!!", algorithm="HS256"),
        "alg_none": jwt.encode(_claims(), None, algorithm="none"),
        "alg_hs512": jwt.encode(_claims(), secret, algorithm="HS512"),
        "aud_errado": jwt.encode(_claims(aud="outro"), secret, algorithm="HS256"),
        "iss_errado": jwt.encode(_claims(iss="outro"), secret, algorithm="HS256"),
        "expirado": jwt.encode(_claims(exp=int(time.time()) - 5), secret, algorithm="HS256"),
        "sem_sid": jwt.encode({k: v for k, v in _claims().items() if k != "sid"}, secret, algorithm="HS256"),
        "lixo": "nao.e.jwt",
    }
    set_cookie(auth_client, ACCESS_COOKIE, tokens[case])
    assert (await auth_client.get("/auth/me")).status_code == 401


async def test_sem_cookie_da_401(auth_client):
    for path in ("/auth/me", "/auth/sessions"):
        assert (await auth_client.get(path)).status_code == 401
    assert (await auth_client.post("/auth/logout")).status_code == 401


# --- CSRF -----------------------------------------------------------------------------------------


async def test_post_autenticado_sem_csrf_ou_diferente_da_403(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    assert (await auth_client.post("/auth/logout")).status_code == 403
    assert (await auth_client.post("/auth/logout", headers={"X-CSRF-Token": "outro.valor"})).status_code == 403
    assert (await auth_client.get("/auth/me")).status_code == 200  # nada foi revogado


async def test_csrf_de_outra_sessao_da_403(auth_app):
    async with make_client(auth_app) as alice, make_client(auth_app) as bob:
        await active_user(alice, auth_app)
        await active_user(bob, auth_app)
        bob_token = bob.cookies.get(CSRF_COOKIE)
        set_cookie(alice, CSRF_COOKIE, bob_token)
        response = await alice.post("/auth/logout", headers={"X-CSRF-Token": bob_token})
        assert response.status_code == 403


@pytest.mark.parametrize("headers", [{"Origin": "https://evil.example"}, {"Origin": ""}, {"Referer": "https://evil.example/x"}])
async def test_login_com_origem_desconhecida_da_403(auth_app, headers):
    transport = httpx.ASGITransport(app=auth_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://testserver", headers=headers) as client:
        response = await client.post("/auth/login", json={"email": unique_email(), "password": "x" * 12})
        assert response.status_code == 403


async def test_login_sem_origin_mas_com_referer_valido(auth_app):
    transport = httpx.ASGITransport(app=auth_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://testserver", headers={"Referer": f"{TEST_ORIGIN}/entrar"}
    ) as client:
        response = await client.post("/auth/login", json={"email": unique_email(), "password": "x" * 12})
        assert response.status_code == 401


# --- Excluir conta --------------------------------------------------------------------------------


async def test_excluir_conta_exige_senha_revoga_e_bloqueia_login(auth_client, auth_app, owner_engine):
    email = await active_user(auth_client, auth_app)
    wrong = await auth_client.request(
        "DELETE", "/auth/account", json={"password": "nao-e-a-senha-certa"}, headers=csrf(auth_client)
    )
    assert wrong.status_code == 400
    response = await auth_client.request(
        "DELETE", "/auth/account", json={"password": STRONG_PASSWORD}, headers=csrf(auth_client)
    )
    assert response.status_code == 200
    assert {header.split("=", 1)[0] for header in response.headers.get_list("set-cookie")} == {
        ACCESS_COOKIE, REFRESH_COOKIE, CSRF_COOKIE,
    }
    assert (await auth_client.get("/auth/me")).status_code == 401
    assert (await login(auth_client, email)).status_code == 401
    user_id = await user_id_of(owner_engine, auth_app, email)
    assert await _scalar(owner_engine, "SELECT count(*) FROM auth_sessions WHERE revoked_at IS NULL") == 0
    assert await _scalar(owner_engine, "SELECT status FROM users WHERE id = :id", id=user_id) == "DISABLED"


async def test_purga_apos_o_prazo_apaga_a_linha_e_mantem_auditoria_anonima(auth_client, auth_app, owner_engine):
    email = await active_user(auth_client, auth_app)
    await auth_client.request("DELETE", "/auth/account", json={"password": STRONG_PASSWORD}, headers=csrf(auth_client))
    user_id = await user_id_of(owner_engine, auth_app, email)
    grace = auth_app.state.settings.ACCOUNT_DELETION_GRACE_DAYS
    sessions = async_sessionmaker(owner_engine)
    async with sessions() as session, session.begin():
        assert await purge_deleted_accounts(session, grace) == 0  # ainda no prazo
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET deleted_at = now() - make_interval(days => :d + 1) WHERE id = :id"),
            {"d": grace, "id": user_id},
        )
    async with sessions() as session, session.begin():
        assert await purge_deleted_accounts(session, grace) == 1
    assert await _scalar(owner_engine, "SELECT count(*) FROM users") == 0
    assert await _scalar(owner_engine, "SELECT count(*) FROM auth_sessions") == 0
    assert await _scalar(owner_engine, "SELECT count(*) FROM audit_events WHERE user_id IS NULL") >= 3
    assert await _scalar(owner_engine, "SELECT count(*) FROM audit_events WHERE user_id IS NOT NULL") == 0


# --- Entrada maliciosa ----------------------------------------------------------------------------

MALICIOUS = [
    "' OR '1'='1' --",
    "'; DROP TABLE users; --",
    "<script>alert(1)</script>",
    "a" * 10_000,
    "nulo\x00byte@exemplo.com",
    "../../etc/passwd",
    "${jndi:ldap://x}",
    "😀" * 300,
]


@pytest.mark.parametrize("payload", MALICIOUS)
async def test_entrada_maliciosa_nos_campos_do_auth_nao_da_500_nem_reflete(auth_client, payload):
    bodies = {
        "/auth/register": {"email": payload, "password": payload, "accept_terms": True, "adult_declaration": True},
        "/auth/login": {"email": payload, "password": payload, "next": payload},
        "/auth/password/forgot": {"email": payload},
        "/auth/password/reset": {"token": payload, "new_password": payload},
        "/auth/verify-email": {"token": payload},
    }
    for path, body in bodies.items():
        response = await auth_client.post(path, json=body)
        assert response.status_code in (400, 401, 403, 413, 422), (path, response.status_code)
        if len(payload) >= 5:
            assert payload not in response.text, path


async def test_senha_maliciosa_valida_no_formato_nao_quebra_o_login(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    for payload in ("' OR '1'='1' -- longa", "<script>alert(1)</script>"):
        response = await login(auth_client, email, password=payload)
        assert response.status_code == 401
        assert payload not in response.text


# --- Redis fora do ar -----------------------------------------------------------------------------


class _DownStore(MemoryStore):
    async def _fail(self, *args, **kwargs):
        from src.core.kv import KeyValueUnavailableError

        raise KeyValueUnavailableError("ConnectionError")

    get = set = incr = incr_by = ttl = delete = _fail


async def test_redis_fora_do_ar_login_e_rotas_autenticadas_dao_503(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    auth_app.state.kv = _DownStore()
    response = await login(auth_client, email)
    assert response.status_code == 503
    assert response.json() == {"detail": "Serviço indisponível"}
    assert (await auth_client.get("/auth/me")).status_code == 503  # denylist inacessível: fail-closed


# --- SMTP real (Mailpit, só em development) -------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("ENVIRONMENT") != "development", reason="Mailpit só em ENVIRONMENT=development"
)
async def test_smtp_entrega_no_mailpit_local():
    import uuid

    from src.main import default_email_sender
    from src.util.email import OutgoingEmail
    from tests.conftest import PROJECT_ROOT, make_settings, read_dotenv

    env = read_dotenv(PROJECT_ROOT / ".env")
    settings = make_settings(SMTP_HOST=env["SMTP_HOST"], SMTP_PORT=int(env["SMTP_PORT"]), SMTP_FROM=env["SMTP_FROM"])
    marker = f"teste-{uuid.uuid4().hex}"
    await default_email_sender(settings).send(
        OutgoingEmail(to="destinatario@teste.local", subject=marker, body="corpo de teste", kind="test")
    )
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{env['MAILPIT_UI_PORT']}") as mailpit:
        found = (await mailpit.get("/api/v1/search", params={"query": f"subject:{marker}"})).json()
        assert found["messages_count"] == 1
        await mailpit.request("DELETE", "/api/v1/messages", json={"IDs": [found["messages"][0]["ID"]]})


# --- Exportar os próprios dados (LGPD, art. 18) ---------------------------------------------------


async def export(client: httpx.AsyncClient, json: dict | None = None) -> httpx.Response:
    body = {"password": STRONG_PASSWORD} if json is None else json
    return await client.post("/auth/account/export", json=body, headers=csrf(client))


async def test_exportar_devolve_so_os_proprios_dados_sem_segredos(auth_app, owner_engine):
    async with make_client(auth_app) as alice, make_client(auth_app) as bob:
        alice_email = await active_user(alice, auth_app)
        bob_email = await active_user(bob, auth_app)
        response = await export(alice)
        assert response.status_code == 200
        assert response.headers["content-disposition"] == 'attachment; filename="sinalume-meus-dados.json"'
        assert response.headers["cache-control"] == "no-store"
        data = response.json()
        assert set(data) == {"exported_at", "account", "sessions", "calls", "events"}
        assert data["account"]["email"] == alice_email
        assert data["account"]["terms_version"]
        assert [item["current"] for item in data["sessions"]] == [True]
        assert {"registered", "email_verified"} <= {event["action"] for event in data["events"]}
        body = response.text
        assert bob_email not in body
        for secret in ("password", "hash", "hmac", "secret", "token", "family", "request_id"):
            assert secret not in body.lower()
    alice_id = await user_id_of(owner_engine, auth_app, alice_email)
    assert await _scalar(
        owner_engine, "SELECT count(*) FROM audit_events WHERE user_id = :id AND action = 'data_exported'", id=alice_id
    ) == 1


async def test_exportar_sem_sessao_da_401(auth_client):
    response = await auth_client.post("/auth/account/export", json={"password": STRONG_PASSWORD})
    assert response.status_code == 401


async def test_exportar_exige_a_senha_csrf_e_post(auth_client, auth_app, owner_engine):
    email = await active_user(auth_client, auth_app)
    assert (await auth_client.get("/auth/account/export")).status_code == 405
    no_csrf = await auth_client.post("/auth/account/export", json={"password": STRONG_PASSWORD})
    assert no_csrf.status_code == 403
    assert (await export(auth_client, json={})).status_code == 422
    extra = await export(auth_client, json={"password": STRONG_PASSWORD, "user_id": str(uuid.uuid4())})
    assert extra.status_code == 422
    wrong = await export(auth_client, json={"password": "nao-e-a-senha-certa"})
    assert wrong.status_code == 400
    assert email not in wrong.text
    user_id = await user_id_of(owner_engine, auth_app, email)
    assert await _scalar(
        owner_engine, "SELECT count(*) FROM audit_events WHERE user_id = :id AND action = 'data_exported'", id=user_id
    ) == 0
    assert not [m for m in outbox(auth_app) if m.kind == "data_exported"]


async def test_exportar_avisa_por_email_sem_dado_exportado(auth_client, auth_app):
    email = await active_user(auth_client, auth_app)
    response = await export(auth_client)
    assert response.status_code == 200
    avisos = [m for m in outbox(auth_app) if m.kind == "data_exported"]
    assert [m.to for m in avisos] == [email]
    corpo = avisos[0].subject + avisos[0].body
    assert "horário de Brasília" in corpo and "/conta" in corpo
    assert email not in corpo  # nem o e-mail exportado vai no corpo (só no destinatário)
    for proibido in ("127.0.0.1", "testclient", "registered", "sessions", "call"):
        assert proibido not in corpo


@pytest.mark.parametrize("auth_settings_overrides", [{"AUTH_EXPORT_RATE_LIMIT": "50/hour"}])
async def test_exportar_com_senha_errada_bloqueia_progressivamente(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    for _ in range(5):
        assert (await export(auth_client, json={"password": "nao-e-a-senha-certa"})).status_code == 400
    locked = await export(auth_client)
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0


@pytest.mark.parametrize("auth_settings_overrides", [{"AUTH_EXPORT_RATE_LIMIT": "2/hour"}])
async def test_exportar_tem_limite_proprio(auth_client, auth_app):
    await active_user(auth_client, auth_app)
    statuses = [(await export(auth_client)).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
