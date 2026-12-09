"""App FastAPI: registro automático de routers, middlewares e headers de segurança."""

import importlib
import importlib.util
import logging
import pkgutil
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core.config import Settings, get_settings, validate_critical_secrets
from src.core.kv import KeyValueStore, create_store
from src.core.rate_limit import RateLimiter, RateLimitMiddleware
from src.db.retention import start_retention, stop_retention
from src.db.session import DatabaseSessionManager
from src.errors.router import (
    internal_error_body,
    payload_too_large_error,
    register_exception_handlers,
    validation_error,
)
from src.ml.executor import InferenceExecutor
from src.ml.registry import load_models
from src.module.auth.security import ACCESS_COOKIE
from src.module.rooms.livekit import create_livekit_gateway
from src.module.signs.ao_vivo import Capacidade
from src.module.signs.extrator import Extrator
from src.module.speech.remote import create_remote_transcriber
from src.module.assistant.agent import criar_motor
from src.module.translation.llm import create_llm_client
from src.util.crypto import Crypto
from src.util.email import EmailSender, MemoryEmailSender, SmtpEmailSender
from src.util.jwt_utils import InvalidAccessToken, decode_access_token
from src.web.frontend import mount_frontend

logger = logging.getLogger("src.main")


def _configure_logging() -> None:
    """A aplicação configura o logger raiz antes de importar o vlibras-translator, cujo
    `logging.basicConfig()` no import viraria o handler raiz (e duplicaria as mensagens).
    Raiz em WARNING (bibliotecas), `src.*` em INFO. Sem dados pessoais nos logs."""
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     [%(name)s] %(message)s"))
        root.addHandler(handler)
        root.setLevel(logging.WARNING)
    logging.getLogger("src").setLevel(logging.INFO)


_configure_logging()

MODULE_PACKAGE = "src.module"
ASSETS_PREFIX = "/assets/"
# Rotas que recebem áudio no corpo bruto: limite SPEECH_MAX_BYTES em vez de MAX_BODY_BYTES.
AUDIO_ROUTES = ("/speech/transcribe", "/speech/gloss")
# Rotas que recebem o tensor de um sinal (32 × 178 float32, ~22 KB): limite bem abaixo do global.
SIGNS_ROUTES = ("/signs/classificar",)
SIGNS_MAX_BYTES = 32 * 1024
CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Content-Type", "X-CSRF-Token", "X-Request-ID"]
_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")

PERMISSIONS_POLICY = ", ".join(
    [
        "camera=(self)",
        "microphone=(self)",
        "accelerometer=()",
        "autoplay=()",
        "display-capture=()",
        "encrypted-media=()",
        "fullscreen=()",
        "geolocation=()",
        "gyroscope=()",
        "magnetometer=()",
        "midi=()",
        "payment=()",
        "picture-in-picture=()",
        "publickey-credentials-get=()",
        "screen-wake-lock=()",
        "serial=()",
        "usb=()",
        "xr-spatial-tracking=()",
    ]
)


def api_csp(nonce: str) -> str:
    return (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}'; "
        f"style-src 'nonce-{nonce}'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )


def docs_csp(nonce: str) -> str:
    # Só em development. Swagger UI vem do CDN usado pelo FastAPI; sem unsafe-*.
    return (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}' https://cdn.jsdelivr.net; "
        "style-src https://cdn.jsdelivr.net; "
        "img-src 'self' data: https://fastapi.tiangolo.com; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )


class SecurityMiddleware:
    """O mais externo: ID de requisição, nonce, headers de segurança em toda resposta
    (inclusive 413, 429 e 500) e o 500 genérico, sem detalhe da exceção."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get("x-request-id", "")
        request_id = incoming if _REQUEST_ID.fullmatch(incoming) else uuid4().hex
        nonce = secrets.token_urlsafe(16)
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["csp_nonce"] = nonce
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
                if "content-security-policy" not in headers:
                    headers["Content-Security-Policy"] = api_csp(nonce)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                # O index.html do app usa "same-origin" (mais estrito); o resto, o padrão.
                if "referrer-policy" not in headers:
                    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Permissions-Policy"] = PERMISSIONS_POLICY
                headers["Cross-Origin-Opener-Policy"] = "same-origin"
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
                # Só os /assets/ do build (nome com hash) podem ficar em cache; o resto é no-store.
                if not (scope["path"].startswith(ASSETS_PREFIX) and "cache-control" in headers):
                    headers["Cache-Control"] = "no-store"
                headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:  # noqa: BLE001 - fronteira final de erro
            # Só o tipo e o ID: a mensagem da exceção pode conter dados do usuário.
            logger.error("Erro não tratado: %s request_id=%s", type(exc).__name__, request_id)
            if started:
                return
            response = JSONResponse(status_code=500, content=internal_error_body(request_id))
            await response(scope, receive, send_with_headers)


class BodyLimitMiddleware:
    """Recusa corpos acima do limite: pelo Content-Length e, sem ele, contando o corpo em streaming.

    `max_bytes` vale para todas as rotas; `route_limits` dá um limite próprio a caminhos exatos
    (ex.: as rotas de áudio, que aceitam mais que o JSON comum)."""

    def __init__(self, app: ASGIApp, max_bytes: int, route_limits: dict[str, int] | None = None) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.route_limits = dict(route_limits or {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = self.route_limits.get(scope["path"], self.max_bytes)
        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            if len(declared) > 20 or not declared.isdigit():
                await self._reject(validation_error("Content-Length inválido"), scope, receive, send)
                return
            if int(declared) > max_bytes:
                await self._reject(payload_too_large_error(), scope, receive, send)
                return

        received = 0
        started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    # HTTPException: o FastAPI a repassa intacta ao ler o corpo.
                    raise payload_too_large_error()
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except HTTPException as exc:
            if exc.status_code != 413 or started:
                raise
            await self._reject(exc, scope, receive, send)

    @staticmethod
    async def _reject(exc: HTTPException, scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        await response(scope, receive, send)


def include_module_routers(app: FastAPI, package: str = MODULE_PACKAGE) -> list[str]:
    """Inclui src/module/<nome>/router.py. Fail-closed: erro de import derruba o startup."""
    root = importlib.import_module(package)
    included = []
    for info in sorted(pkgutil.iter_modules(root.__path__), key=lambda item: item.name):
        if not info.ispkg:
            continue
        module_name = f"{package}.{info.name}.router"
        if importlib.util.find_spec(module_name) is None:
            continue
        module = importlib.import_module(module_name)
        router = getattr(module, "router", None)
        if not isinstance(router, APIRouter):
            raise RuntimeError(f"{module_name} não define `router: APIRouter`")
        app.include_router(router)
        included.append(info.name)
    return included


def create_database(settings: Settings) -> DatabaseSessionManager:
    return DatabaseSessionManager(
        settings.DATABASE_URL.get_secret_value(),
        {
            "pool_size": settings.DB_POOL_SIZE,
            "max_overflow": settings.DB_MAX_OVERFLOW,
            "pool_timeout": settings.DB_POOL_TIMEOUT_SECONDS,
        },
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    validate_critical_secrets(settings)
    app.state.crypto = Crypto(settings.HMAC_SECRET_KEY.get_secret_value(), settings.FERNET_KEYS.get_secret_value())
    db = create_database(settings)
    try:
        # Fail-closed: a API não sobe se o usuário do banco puder contornar o RLS.
        await db.assert_least_privilege()
    except BaseException:
        await db.close()
        raise
    app.state.db = db
    executor = InferenceExecutor(settings.ML_MAX_WORKERS)
    try:
        app.state.models = load_models(settings) if settings.ML_PRELOAD else None
    except BaseException:
        executor.shutdown()
        await db.close()
        raise
    app.state.ml_executor = executor
    # LLM da tradução (docs/ai-and-translation.md). Os testes injetam um cliente falso em app.state.llm.
    created_llm = app.state.llm is None
    if created_llm:
        app.state.llm = create_llm_client(settings)
    # Assistente do guia de sinais (docs/adr/011-assistente-com-agno.md). Os testes injetam um motor com
    # transporte falso em app.state.assistant.
    created_assistant = app.state.assistant is None
    if created_assistant:
        app.state.assistant = criar_motor(settings)
    # LiveKit da videochamada (docs/architecture.md). Os testes injetam um falso em app.state.livekit.
    created_livekit = app.state.livekit is None
    if created_livekit:
        app.state.livekit = create_livekit_gateway(
            settings.LIVEKIT_URL, settings.LIVEKIT_API_KEY, settings.LIVEKIT_API_SECRET.get_secret_value()
        )
    # Transcrição remota, só com TRANSCRIPTION_PROVIDER=groq. Os testes injetam um falso em app.state.transcriber.
    created_transcriber = app.state.transcriber is None
    if created_transcriber:
        app.state.transcriber = create_remote_transcriber(settings)
    retention = (
        start_retention(db, app.state.kv, settings.DATA_RETENTION_DAYS, settings.RETENTION_INTERVAL_HOURS)
        if settings.RETENTION_INTERVAL_HOURS > 0
        else None
    )
    logger.info("API pronta")
    try:
        yield
    finally:
        await stop_retention(retention)
        if app.state.transcriber is not None and created_transcriber:
            await app.state.transcriber.aclose()
        app.state.transcriber = None
        if app.state.llm is not None and created_llm:
            await app.state.llm.aclose()
        app.state.llm = None
        if created_assistant:
            app.state.assistant = None
        if app.state.livekit is not None and created_livekit:
            await app.state.livekit.aclose()
        app.state.livekit = None
        app.state.models = None
        app.state.ml_executor = None
        executor.shutdown()
        app.state.db = None
        await db.close()
        await app.state.kv.close()


def access_user_resolver(settings: Settings):
    """Para a chave `user:<uuid>` do rate limit: só a assinatura do JWT do cookie, sem banco
    (a denylist e a conta são conferidas depois, no CurrentUserDep)."""
    from starlette.requests import HTTPConnection

    def resolve(scope: Scope) -> str | None:
        token = HTTPConnection(scope).cookies.get(ACCESS_COOKIE)
        if not token:
            return None
        try:
            claims = decode_access_token(
                token,
                secret=settings.JWT_SECRET_KEY.get_secret_value(),
                issuer=settings.JWT_ISSUER,
                audience=settings.JWT_AUDIENCE,
            )
        except InvalidAccessToken:
            return None
        return str(claims.user_id)

    return resolve


def default_email_sender(settings: Settings) -> EmailSender:
    if settings.ENVIRONMENT == "test":
        return MemoryEmailSender()
    return SmtpEmailSender(
        host=settings.SMTP_HOST,
        port=settings.SMTP_PORT,
        sender=settings.SMTP_FROM,
        user=settings.SMTP_USER,
        password=settings.SMTP_PASSWORD.get_secret_value(),
        starttls=settings.SMTP_STARTTLS,
        timeout=settings.SMTP_TIMEOUT_SECONDS,
    )


def _register_docs(app: FastAPI) -> None:
    @app.get("/docs", include_in_schema=False)
    async def swagger_ui(request: Request) -> HTMLResponse:
        nonce = request.state.csp_nonce
        page = get_swagger_ui_html(openapi_url="/openapi.json", title="Tradutor Libras - API")
        # O nonce é gerado no servidor (secrets.token_urlsafe), nunca vem do usuário; só o /docs do dev.
        html = bytes(page.body).decode("utf-8").replace("<script", f'<script nonce="{nonce}"')  # nosemgrep: python.django.security.injection.raw-html-format.raw-html-format
        return HTMLResponse(html, headers={"Content-Security-Policy": docs_csp(nonce)})


def create_app(
    settings: Settings | None = None,
    module_package: str = MODULE_PACKAGE,
    rate_limiter: RateLimiter | None = None,
    kv_store: KeyValueStore | None = None,
    email_sender: EmailSender | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    development = settings.ENVIRONMENT == "development"

    app = FastAPI(
        title="Tradutor Libras",
        debug=False,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json" if development else None,
    )
    app.state.settings = settings
    app.state.models = None
    # `rate_limiter` só é injetado nos testes; o padrão segue o ambiente (Redis fora de test).
    app.state.rate_limiter = rate_limiter or RateLimiter(
        settings.rate_limit_storage_uri, settings.RATE_LIMIT_DEFAULT
    )
    # Força bruta e denylist: Redis fora de test. Banco e Crypto entram no lifespan.
    app.state.kv = kv_store or create_store(settings.ENVIRONMENT, settings.REDIS_URL)
    app.state.email_sender = email_sender or default_email_sender(settings)
    app.state.db = None
    app.state.crypto = None
    app.state.ml_executor = None
    app.state.llm = None
    app.state.assistant = None
    app.state.livekit = None
    app.state.transcriber = None
    # Extração dos sinais no servidor (docs/balanceamento.md): sessões abertas neste processo e quem cria
    # os modelos de cada sessão (os testes trocam por um falso).
    app.state.signs_live = Capacidade(settings.SIGNS_LIVE_MAX_SESSIONS)
    app.state.signs_live_factory = Extrator

    register_exception_handlers(app)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    if development:
        _register_docs(app)

    include_module_routers(app, module_package)
    if settings.FRONTEND_DIST_DIR is not None and settings.PLAYER_ORIGIN is not None:
        livekit_origins = (
            (settings.LIVEKIT_URL, settings.livekit_http_origin)
            if settings.LIVEKIT_URL and settings.livekit_http_origin
            else ()
        )
        mount_frontend(
            app, settings.FRONTEND_DIST_DIR, settings.PLAYER_ORIGIN, settings.MEDIAPIPE_MODEL_DIR, livekit_origins
        )

    # add_middleware põe cada um por fora do anterior. Ordem final, de fora para dentro:
    # Security -> BodyLimit -> CORS -> rate limit -> rotas.
    app.add_middleware(
        RateLimitMiddleware, limiter=app.state.rate_limiter, user_resolver=access_user_resolver(settings)
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ALLOWED_ORIGINS,
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        allow_credentials=True,
        expose_headers=["X-Request-ID"],
        max_age=600,
    )
    app.add_middleware(
        BodyLimitMiddleware,
        max_bytes=settings.MAX_BODY_BYTES,
        route_limits={
            **{path: settings.SPEECH_MAX_BYTES for path in AUDIO_ROUTES},
            **dict.fromkeys(SIGNS_ROUTES, SIGNS_MAX_BYTES),
        },
    )
    app.add_middleware(SecurityMiddleware)
    return app


app = create_app()
