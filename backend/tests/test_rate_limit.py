"""RateLimitMiddleware (ver docs/adr/008-rate-limit-asgi-no-redis.md)."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.responses import StreamingResponse

from src.core.rate_limit import RateLimiter, rate_limit_keys
from src.main import create_app
from tests.conftest import RATE_LIMIT_PER_MINUTE, TEST_ENVIRONMENT, make_settings, memory_limiter
from tests.test_security_hardening import assert_security_headers

CHUNKS = [f"pedaco-{i};".encode() for i in range(5)]


def _limited_app(limit: str = "2/minute") -> FastAPI:
    return create_app(make_settings(), rate_limiter=RateLimiter("async+memory://", limit))


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _drive(app: FastAPI, scope_type: str, path: str, first_message: dict) -> list[dict]:
    """Simulador ASGI mínimo: devolve todas as mensagens que o app enviou."""
    sent: list[dict] = []
    delivered = False

    async def receive() -> dict:
        nonlocal delivered
        if not delivered:
            delivered = True
            return first_message
        await asyncio.sleep(3600)  # cliente conectado, sem mais mensagens
        return {}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": scope_type,
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "http" if scope_type == "http" else "ws",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"t")],
        "client": ("127.0.0.1", 50000),
        "server": ("t", 80),
        "root_path": "",
        "subprotocols": [],
    }
    await asyncio.wait_for(app(scope, receive, send), timeout=10)
    return sent


# 1 ---------------------------------------------------------------------------


async def test_streaming_atravessa_o_app_com_um_unico_start():
    app = create_app(make_settings())

    async def gerar():
        for chunk in CHUNKS:
            yield chunk

    @app.get("/_test/stream")
    async def stream() -> StreamingResponse:
        return StreamingResponse(gerar(), media_type="text/plain")

    sent = await _drive(app, "http", "/_test/stream", {"type": "http.request", "body": b"", "more_body": False})
    starts = [m for m in sent if m["type"] == "http.response.start"]
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert len(starts) == 1
    assert starts[0]["status"] == 200
    assert body == b"".join(CHUNKS)


# 2 ---------------------------------------------------------------------------


async def test_429_tem_headers_de_seguranca_retry_after_e_corpo_padrao():
    async with _client(_limited_app()) as http:
        assert (await http.get("/healthz")).status_code == 200
        assert (await http.get("/healthz")).status_code == 200
        response = await http.get("/healthz")
    assert response.status_code == 429
    assert response.json() == {"detail": "Muitas requisições. Tente mais tarde"}
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert_security_headers(response)


# 3 ---------------------------------------------------------------------------


@pytest.mark.skipif(
    TEST_ENVIRONMENT != "development",
    reason="precisa de Redis (ENVIRONMENT=development); memory:// é por processo",
)
async def test_limite_vale_entre_duas_instancias_no_mesmo_redis():
    first, second = create_app(make_settings()), create_app(make_settings())
    assert first.state.rate_limiter is not second.state.rate_limiter
    async with _client(first) as http:
        for _ in range(RATE_LIMIT_PER_MINUTE):
            assert (await http.get("/healthz")).status_code == 200
    async with _client(second) as http:
        assert (await http.get("/healthz")).status_code == 429


# 4 ---------------------------------------------------------------------------


def test_chave_inclui_usuario_quando_autenticado():
    anon = {"client": ("10.0.0.1", 1), "state": {}}
    user = {"client": ("10.0.0.1", 1), "state": {"user_id": "3f0c9a52-0000-4000-8000-000000000001"}}
    assert rate_limit_keys(anon) == ["ip:10.0.0.1"]
    assert rate_limit_keys(user) == ["ip:10.0.0.1", "user:3f0c9a52-0000-4000-8000-000000000001"]


async def test_limite_do_usuario_e_do_ip_sao_contados_separados():
    limiter = RateLimiter("async+memory://", "2/minute")
    # Mesmo usuário em dois IPs: o limite do usuário acaba primeiro.
    assert await limiter.check(["ip:10.0.0.1", "user:u1"]) is None
    assert await limiter.check(["ip:10.0.0.2", "user:u1"]) is None
    assert await limiter.check(["ip:10.0.0.3", "user:u1"]) is not None
    # O IP 10.0.0.3 só foi usado uma vez: sem o usuário, ainda passa.
    assert await limiter.check(["ip:10.0.0.3"]) is None
    # Outro usuário no IP 10.0.0.1 (já com 1 acesso) passa uma vez e depois o IP bloqueia.
    assert await limiter.check(["ip:10.0.0.1", "user:u2"]) is None
    assert await limiter.check(["ip:10.0.0.1", "user:u3"]) is not None


# 5 ---------------------------------------------------------------------------


async def test_redis_fora_do_ar_responde_503_sem_detalhe(caplog):
    # Porta 1 em loopback: conexão recusada na hora.
    down = RateLimiter("async+redis://:senha-de-teste@127.0.0.1:1/0", "30/minute")
    app = create_app(make_settings(), rate_limiter=down)
    async with _client(app) as http:
        response = await http.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"detail": "Serviço indisponível"}
    assert "senha-de-teste" not in response.text and "127.0.0.1:1" not in response.text
    assert "senha-de-teste" not in caplog.text
    assert_security_headers(response)


# 6 ---------------------------------------------------------------------------


async def test_websocket_acima_do_limite_fecha_com_1008_antes_do_accept():
    app = _limited_app()
    accepted = []

    @app.websocket("/_test/ws")
    async def ws(websocket: WebSocket) -> None:
        accepted.append(True)
        await websocket.accept()
        await websocket.close()

    async with _client(app) as http:
        await http.get("/healthz")
        await http.get("/healthz")
    sent = await _drive(app, "websocket", "/_test/ws", {"type": "websocket.connect"})
    assert sent == [{"type": "websocket.close", "code": 1008}]
    assert accepted == []


# 7 ---------------------------------------------------------------------------


async def test_rota_inexistente_tambem_conta():
    async with _client(_limited_app()) as http:
        assert (await http.get("/nao-existe-1")).status_code == 404
        assert (await http.get("/nao-existe-2")).status_code == 404
        assert (await http.get("/healthz")).status_code == 429


def test_rate_limit_default_invalido_e_rejeitado_na_config():
    with pytest.raises(ValueError):
        make_settings(RATE_LIMIT_DEFAULT="muitas por minuto")


def test_memory_limiter_dos_testes_nao_usa_redis():
    assert type(memory_limiter().storage).__name__ == "MemoryStorage"


def test_middleware_identifica_o_usuario_pelo_jwt_do_cookie():
    import uuid
    from datetime import timedelta

    from src.main import access_user_resolver
    from src.util.jwt_utils import encode_access_token
    from tests.conftest import make_settings

    settings = make_settings()
    user_id = uuid.uuid4()
    token = encode_access_token(
        secret=settings.JWT_SECRET_KEY.get_secret_value(), issuer=settings.JWT_ISSUER, audience=settings.JWT_AUDIENCE,
        ttl=timedelta(minutes=5), user_id=user_id, session_id=uuid.uuid4(), role="USER",
    )
    resolve = access_user_resolver(settings)

    def scope(cookie: str | None) -> dict:
        headers = [(b"cookie", f"__Host-sl_at={cookie}".encode())] if cookie else []
        return {"type": "http", "headers": headers}

    assert resolve(scope(token)) == str(user_id)
    assert resolve(scope(token[:-2] + "xx")) is None  # assinatura inválida não vira chave de usuário
    assert resolve(scope(None)) is None
