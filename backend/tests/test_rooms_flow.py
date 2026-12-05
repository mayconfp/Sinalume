"""Videochamada com convite (docs/architecture.md): fluxo, anti-IDOR, convite, token do LiveKit,
webhook assinado e RLS no banco. O LiveKit é falso só no "fechar a sala"; token e webhook usam o SDK."""

import base64
import hashlib
import json
import logging
import secrets
import uuid

import jwt
import pytest
from livekit import api
from sqlalchemy import text

from src.core.config import ConfigError, validate_critical_secrets
from src.module.rooms.livekit import LiveKitGateway
from src.util.qr import qr_matrix
from tests.conftest import make_client, make_settings, requires_db

LK_URL = "wss://lk.sinalume.test"
LK_KEY = "APIchaveteste"
LK_SECRET = secrets.token_urlsafe(32)


class FakeLiveKit(LiveKitGateway):
    """Token e webhook de verdade (SDK); só o "fechar a sala" é registrado em vez de ir à rede."""

    def __init__(self) -> None:
        super().__init__(LK_URL, LK_KEY, LK_SECRET)
        self.deleted: list[str] = []

    async def delete_room(self, room: str) -> None:
        self.deleted.append(room)


@pytest.fixture
def auth_settings_overrides():
    return {
        "LIVEKIT_URL": LK_URL,
        "LIVEKIT_API_KEY": LK_KEY,
        "LIVEKIT_API_SECRET": LK_SECRET,
        "ROOMS_RATE_LIMIT": "1000/minute",
        "ROOMS_ACCEPT_RATE_LIMIT": "1000/minute",
    }


@pytest.fixture
async def rooms_app(auth_app):
    auth_app.state.livekit = FakeLiveKit()
    return auth_app


async def _logged(app):
    from tests.auth_support import active_user

    http = make_client(app)
    await http.__aenter__()
    http.email = await active_user(http, app)
    return http


@pytest.fixture
async def host(rooms_app):
    http = await _logged(rooms_app)
    yield http
    await http.__aexit__(None, None, None)


@pytest.fixture
async def guest(rooms_app):
    http = await _logged(rooms_app)
    yield http
    await http.__aexit__(None, None, None)


@pytest.fixture
async def stranger(rooms_app):
    http = await _logged(rooms_app)
    yield http
    await http.__aexit__(None, None, None)


async def post(client, path, body=None):
    from tests.auth_support import csrf

    return await client.post(path, json=body, headers=csrf(client))


def token_of(invite_url: str) -> str:
    prefix = "http://localhost:5173/chamada/entrar#convite="
    assert invite_url.startswith(prefix), invite_url
    return invite_url[len(prefix):]


async def new_call(client) -> str:
    response = await post(client, "/rooms")
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def invite(client, call_id) -> str:
    response = await post(client, f"/rooms/{call_id}/invites")
    assert response.status_code == 201, response.text
    return token_of(response.json()["url"])


async def joined_call(host, guest) -> str:
    call_id = await new_call(host)
    token = await invite(host, call_id)
    response = await post(guest, "/rooms/invites/accept", {"token": token})
    assert response.status_code == 200, response.text
    assert response.json() == {"call_id": call_id}
    return call_id


def claims(livekit_jwt: str) -> dict:
    return jwt.decode(livekit_jwt, LK_SECRET, algorithms=["HS256"], options={"verify_aud": False})


async def room_and_identities(owner_engine, call_id) -> tuple[str, dict[str, str]]:
    async with owner_engine.connect() as conn:
        room = (await conn.execute(text("SELECT livekit_room FROM calls WHERE id = :id"), {"id": call_id})).scalar_one()
        rows = (
            await conn.execute(
                text("SELECT role, livekit_identity FROM call_participants WHERE call_id = :id"), {"id": call_id}
            )
        ).all()
    return room, {row.role: row.livekit_identity for row in rows}


def signed_webhook(payload: dict, secret: str = LK_SECRET) -> tuple[bytes, str]:
    body = json.dumps(payload).encode()
    digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
    return body, api.AccessToken(LK_KEY, secret).with_sha256(digest).to_jwt()


async def send_webhook(client, body: bytes, auth: str | None):
    headers = {"content-type": "application/webhook+json"}
    if auth is not None:
        headers["authorization"] = auth
    return await client.post("/livekit/webhook", content=body, headers=headers)


# --- Fluxo feliz -------------------------------------------------------------------------------------


@requires_db
async def test_criar_convidar_aceitar_token_e_encerrar(host, guest, rooms_app, owner_engine):
    call_id = await new_call(host)
    state = (await host.get(f"/rooms/{call_id}")).json()
    assert state["role"] == "host" and not state["ended"] and not state["has_guest"]

    invite_response = await post(host, f"/rooms/{call_id}/invites")
    body = invite_response.json()
    assert set(body) == {"url", "expires_at", "qr"}
    token = token_of(body["url"])
    assert len(token) == 43
    # O QR é o mesmo link do convite, como matriz quadrada de "0"/"1".
    assert body["qr"] == qr_matrix(body["url"])
    assert all(len(row) == len(body["qr"]) and set(row) <= {"0", "1"} for row in body["qr"])

    accepted = await post(guest, "/rooms/invites/accept", {"token": token})
    assert accepted.json() == {"call_id": call_id}
    guest_state = (await guest.get(f"/rooms/{call_id}")).json()
    assert guest_state["role"] == "guest" and guest_state["has_guest"]
    assert (await host.get(f"/rooms/{call_id}")).json()["has_guest"] is True

    room, identities = await room_and_identities(owner_engine, call_id)
    for client, role in ((host, "host"), (guest, "guest")):
        response = await post(client, f"/rooms/{call_id}/token")
        assert response.status_code == 200
        assert response.json()["url"] == LK_URL
        decoded = claims(response.json()["token"])
        assert decoded["sub"] == identities[role]
        assert decoded["video"]["room"] == room

    ended = await post(host, f"/rooms/{call_id}/end")
    assert ended.status_code == 200 and ended.json()["ended"] is True
    assert rooms_app.state.livekit.deleted == [room]
    assert (await post(guest, f"/rooms/{call_id}/token")).status_code == 409
    # Encerrar de novo não fecha a sala de novo.
    assert (await post(host, f"/rooms/{call_id}/end")).status_code == 200
    assert rooms_app.state.livekit.deleted == [room]


@requires_db
async def test_token_do_livekit_da_so_uma_sala_sem_admin_e_validade_curta(host, guest, owner_engine):
    call_id = await joined_call(host, guest)
    decoded = claims((await post(guest, f"/rooms/{call_id}/token")).json()["token"])
    video = decoded["video"]
    assert video["roomJoin"] is True
    assert video["canPublishSources"] == ["camera", "microphone"]
    for forbidden in ("roomAdmin", "roomCreate", "roomRecord", "roomList", "ingressAdmin", "recorder", "agent"):
        assert not video.get(forbidden), forbidden
    assert decoded["exp"] - decoded["nbf"] <= 600
    assert decoded["roomConfig"]["maxParticipants"] == 2
    # Nada que identifique a pessoa: nem e-mail nem o UUID da conta.
    raw = json.dumps(decoded)
    assert guest.email not in raw and host.email not in raw
    async with owner_engine.connect() as conn:
        user_ids = (await conn.execute(text("SELECT user_id FROM call_participants"))).scalars().all()
    assert all(str(uid) not in raw for uid in user_ids)
    assert decoded["name"] == "Convidado"


@requires_db
async def test_nova_chamada_encerra_a_anterior(host, rooms_app, owner_engine):
    first = await new_call(host)
    room, _ = await room_and_identities(owner_engine, first)
    second = await new_call(host)
    assert first != second
    assert (await host.get(f"/rooms/{first}")).json()["ended"] is True
    assert (await host.get(f"/rooms/{second}")).json()["ended"] is False
    assert rooms_app.state.livekit.deleted == [room]


# --- Anti-IDOR ---------------------------------------------------------------------------------------


@requires_db
async def test_estranho_nao_ve_nao_convida_nao_pega_token_nem_encerra(host, guest, stranger, rooms_app):
    call_id = await joined_call(host, guest)
    assert (await stranger.get(f"/rooms/{call_id}")).status_code == 404
    for path in (f"/rooms/{call_id}/invites", f"/rooms/{call_id}/token", f"/rooms/{call_id}/end"):
        response = await post(stranger, path)
        assert response.status_code == 404, path
        assert "token" not in response.json()
    assert (await stranger.get(f"/rooms/{uuid.uuid4()}")).status_code == 404
    assert rooms_app.state.livekit.deleted == []


@requires_db
async def test_convidado_nao_convida_nem_encerra(host, guest, rooms_app):
    call_id = await joined_call(host, guest)
    assert (await post(guest, f"/rooms/{call_id}/invites")).status_code == 403
    assert (await post(guest, f"/rooms/{call_id}/end")).status_code == 403
    assert rooms_app.state.livekit.deleted == []


@requires_db
async def test_id_que_nao_e_uuid_da_422(host):
    assert (await host.get("/rooms/1")).status_code == 422
    assert (await post(host, "/rooms/..%2F..%2Fusers/token")).status_code in (404, 422)


# --- Convite -----------------------------------------------------------------------------------------


@requires_db
async def test_convite_reusado_da_a_mesma_resposta(host, guest, stranger):
    call_id = await new_call(host)
    token = await invite(host, call_id)
    assert (await post(guest, "/rooms/invites/accept", {"token": token})).status_code == 200
    reused = await post(stranger, "/rooms/invites/accept", {"token": token})
    assert reused.status_code == 400
    assert reused.json() == {"detail": "Convite inválido ou vencido"}


@requires_db
async def test_recusas_do_convite_tem_todas_a_mesma_mensagem(host, guest, stranger, owner_engine):
    call_id = await new_call(host)
    old = await invite(host, call_id)
    current = await invite(host, call_id)  # anula o anterior
    responses = {
        "inexistente": await post(guest, "/rooms/invites/accept", {"token": "A" * 43}),
        "anulado": await post(guest, "/rooms/invites/accept", {"token": old}),
        "quem_criou": await post(host, "/rooms/invites/accept", {"token": current}),
    }
    expired = await invite(host, call_id)
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE call_invites SET expires_at = now() - interval '1 second' WHERE revoked_at IS NULL"))
    responses["vencido"] = await post(guest, "/rooms/invites/accept", {"token": expired})

    other_call = await new_call(stranger)
    ended_token = await invite(stranger, other_call)
    await post(stranger, f"/rooms/{other_call}/end")
    responses["chamada_encerrada"] = await post(guest, "/rooms/invites/accept", {"token": ended_token})

    for case, response in responses.items():
        assert response.status_code == 400, case
        assert response.json() == {"detail": "Convite inválido ou vencido"}, case


@requires_db
async def test_chamada_com_convidado_nao_gera_outro_convite(host, guest):
    call_id = await joined_call(host, guest)
    assert (await post(host, f"/rooms/{call_id}/invites")).status_code == 409


@requires_db
async def test_chamada_cheia_recusa_aceite_concorrente(host, guest, stranger, owner_engine):
    """Dois convites válidos ao mesmo tempo (inserido direto no banco): só um entra."""
    call_id = await new_call(host)
    first = await invite(host, call_id)
    second = secrets.token_urlsafe(32)
    crypto = host_app_crypto(host)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO call_invites (id, call_id, token_hmac, expires_at, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :c, :h, now() + interval '5 minutes', now(), now())"
            ),
            {"c": call_id, "h": crypto.token_hmac("call-invite:" + second)},
        )
    assert (await post(guest, "/rooms/invites/accept", {"token": first})).status_code == 200
    full = await post(stranger, "/rooms/invites/accept", {"token": second})
    assert full.status_code == 400 and full.json() == {"detail": "Convite inválido ou vencido"}


def host_app_crypto(client):
    return client._transport.app.state.crypto


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"token": ""},
        {"token": "A" * 42},
        {"token": "A" * 44},
        {"token": "A" * 42 + "/"},
        {"token": "<script>" + "A" * 35},
        {"token": "A" * 43, "call_id": str(uuid.uuid4())},
        {"token": 12345},
        {"token": ["A" * 43]},
    ],
)
@requires_db
async def test_aceite_com_entrada_malformada_da_422(guest, body):
    response = await post(guest, "/rooms/invites/accept", body)
    assert response.status_code == 422
    assert "<script>" not in response.text


@requires_db
async def test_criar_chamada_ignora_corpo_e_nao_aceita_campos(host):
    from tests.auth_support import csrf

    response = await host.post("/rooms", json={"host_user_id": str(uuid.uuid4())}, headers=csrf(host))
    # Rota sem corpo: o JSON enviado é ignorado; o dono é sempre quem está logado.
    assert response.status_code == 201


# --- Sessão, CSRF e LiveKit desligado ----------------------------------------------------------------


@requires_db
async def test_sem_sessao_401_e_sem_csrf_403(rooms_app, host):
    async with make_client(rooms_app) as anonymous:
        assert (await anonymous.post("/rooms")).status_code == 401
        assert (await anonymous.post("/rooms/invites/accept", json={"token": "A" * 43})).status_code == 401
    assert (await host.post("/rooms")).status_code == 403
    call_id = await new_call(host)
    assert (await host.post(f"/rooms/{call_id}/token")).status_code == 403


@requires_db
async def test_livekit_desligado_da_503(rooms_app, host):
    rooms_app.state.livekit = None
    response = await post(host, "/rooms")
    assert response.status_code == 503
    assert response.json() == {"detail": "Chamada indisponível"}


# --- Webhook -----------------------------------------------------------------------------------------


@requires_db
async def test_webhook_assinado_marca_presenca_e_repetir_nao_muda(host, guest, owner_engine):
    call_id = await joined_call(host, guest)
    room, identities = await room_and_identities(owner_engine, call_id)
    assert (await host.get(f"/rooms/{call_id}")).json()["other_present"] is False

    joined = {"event": "participant_joined", "room": {"name": room}, "participant": {"identity": identities["guest"]}}
    for _ in range(2):
        response = await send_webhook(host, *signed_webhook(joined))
        assert response.status_code == 204
    assert (await host.get(f"/rooms/{call_id}")).json()["other_present"] is True

    left = {**joined, "event": "participant_left"}
    assert (await send_webhook(host, *signed_webhook(left))).status_code == 204
    assert (await host.get(f"/rooms/{call_id}")).json()["other_present"] is False


@requires_db
async def test_webhook_sem_assinatura_ou_adulterado_e_recusado(host, guest, owner_engine, caplog):
    call_id = await joined_call(host, guest)
    room, identities = await room_and_identities(owner_engine, call_id)
    payload = {"event": "participant_joined", "room": {"name": room}, "participant": {"identity": identities["guest"]}}
    body, auth = signed_webhook(payload)
    tampered = body.replace(b"participant_joined", b"participant_left ")
    caplog.set_level(logging.INFO)
    cases = {
        "sem_header": await send_webhook(host, body, None),
        "segredo_errado": await send_webhook(host, *signed_webhook(payload, secret=secrets.token_urlsafe(32))),
        "corpo_adulterado": await send_webhook(host, tampered, auth),
        "lixo": await send_webhook(host, b"nao-e-json", "Bearer x.y.z"),
    }
    for case, response in cases.items():
        assert response.status_code == 401, case
    assert (await host.get(f"/rooms/{call_id}")).json()["other_present"] is False
    assert room not in caplog.text and identities["guest"] not in caplog.text


@requires_db
async def test_webhook_de_evento_desconhecido_ou_sala_de_fora_nao_muda_nada(host, guest, owner_engine):
    call_id = await joined_call(host, guest)
    _, identities = await room_and_identities(owner_engine, call_id)
    for payload in (
        {"event": "track_published", "room": {"name": "qualquer"}},
        {"event": "participant_joined", "room": {"name": "sl-outra"}, "participant": {"identity": identities["guest"]}},
    ):
        assert (await send_webhook(host, *signed_webhook(payload))).status_code == 204
    assert (await host.get(f"/rooms/{call_id}")).json()["other_present"] is False


@requires_db
async def test_webhook_com_corpo_grande_e_recusado(host):
    body, auth = signed_webhook({"event": "room_started", "room": {"name": "x" * 70_000}})
    response = await send_webhook(host, body, auth)
    assert response.status_code == 413


# --- RLS no banco ------------------------------------------------------------------------------------


async def _as_app_user(app_engine, user_id, sql, params=None):
    async with app_engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
        return (await conn.execute(text(sql), params or {})).all()


@requires_db
async def test_rls_estranho_nao_le_chamada_participantes_nem_convites(host, guest, stranger, rooms_app, app_engine, owner_engine):
    from tests.auth_support import user_id_of

    call_id = await joined_call(host, guest)
    await invite(stranger, await new_call(stranger))  # outra chamada, com convite ativo
    stranger_id = await user_id_of(owner_engine, rooms_app, stranger.email)
    guest_id = await user_id_of(owner_engine, rooms_app, guest.email)

    assert await _as_app_user(app_engine, stranger_id, "SELECT id FROM calls WHERE id = :c", {"c": call_id}) == []
    assert (
        await _as_app_user(app_engine, stranger_id, "SELECT id FROM call_participants WHERE call_id = :c", {"c": call_id})
        == []
    )
    # O convidado vê a chamada e os dois lados, mas nenhum convite (nem os da própria chamada).
    assert len(await _as_app_user(app_engine, guest_id, "SELECT id FROM call_participants WHERE call_id = :c", {"c": call_id})) == 2
    assert await _as_app_user(app_engine, guest_id, "SELECT id FROM call_invites") == []
    # Sem contexto, nada aparece.
    async with app_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM calls"))).scalar_one() == 0


@requires_db
async def test_rls_api_nao_le_token_do_convite_nem_se_poe_como_convidado(host, rooms_app, app_engine, owner_engine):
    from sqlalchemy.exc import DBAPIError

    from tests.auth_support import user_id_of

    call_id = await new_call(host)
    await invite(host, call_id)
    host_id = await user_id_of(owner_engine, rooms_app, host.email)
    with pytest.raises(DBAPIError):
        await _as_app_user(app_engine, host_id, "SELECT token_hmac FROM call_invites")
    with pytest.raises(DBAPIError):
        # Entrar como convidado só pela função do convite.
        await _as_app_user(
            app_engine,
            host_id,
            "INSERT INTO call_participants (id, call_id, user_id, role, livekit_identity, created_at, updated_at)"
            " VALUES (gen_random_uuid(), :c, :u, 'guest', 'p-xxxxxxxxxx', now(), now())",
            {"c": call_id, "u": host_id},
        )
    with pytest.raises(DBAPIError):
        await _as_app_user(app_engine, host_id, "UPDATE call_participants SET joined_at = now()")


# --- Configuração ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["https://lk.exemplo.test", "wss://lk.exemplo.test/", "wss://lk.exemplo.test/caminho", "wss://user@lk.test", "lk.test"],
)
def test_livekit_url_so_aceita_origem_ws(url):
    with pytest.raises(ValueError):
        make_settings(LIVEKIT_URL=url)


def test_livekit_ligado_exige_chave_e_segredo_forte():
    settings = make_settings(LIVEKIT_URL=LK_URL, LIVEKIT_API_KEY="", LIVEKIT_API_SECRET="curto")
    with pytest.raises(ConfigError) as error:
        validate_critical_secrets(settings)
    message = str(error.value)
    assert "LIVEKIT_API_KEY" in message and "LIVEKIT_API_SECRET" in message
    assert "curto" not in message


def test_livekit_vazio_fica_desligado():
    settings = make_settings(LIVEKIT_URL="")
    assert settings.livekit_enabled is False
    validate_critical_secrets(settings)


def test_csp_do_app_libera_so_a_origem_do_livekit():
    from src.web.frontend import app_csp

    settings = make_settings(LIVEKIT_URL=LK_URL)
    csp = app_csp("n", "http://127.0.0.1:8001", (settings.LIVEKIT_URL, settings.livekit_http_origin))
    assert "connect-src 'self' wss://lk.sinalume.test https://lk.sinalume.test;" in csp
    assert "unsafe" not in csp
