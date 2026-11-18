"""Servidor do player do avatar (VLibras), numa origem separada do app (ver docs/architecture.md).

- Serve a nossa página (`static/index.html` + `static/player.js`), o build Unity (LGPL-3.0, conferido
  por SHA-256 no startup) e os sinais (GPL-3.0), só pelos nomes do manifesto versionado.
- CSP próprio com `'unsafe-eval'` (o Unity chama os callbacks por `eval`): só nesta origem.
- Sinais com `no-store`: o navegador não guarda quais palavras foram sinalizadas.
- Só GET/HEAD; nenhum cookie é lido ou gravado.
"""

import html
import logging
import secrets
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.ml import registry, safe_load
from src.player_server.config import PlayerSettings, get_player_settings

logger = logging.getLogger("src.player_server")

STATIC_DIR = Path(__file__).resolve().parent / "static"
PLAYER_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-player-webjs-5389767.sha256"
NONCE_PLACEHOLDER = "__CSP_NONCE__"
ORIGIN_PLACEHOLDER = "__APP_ORIGIN__"
MAX_PATH = 512
# Nome de sinal: o maior tem 105 caracteres; em UTF-8 e com acentos decompostos, folga de 4x.
MAX_SIGN_BYTES = 420
TARGET_TYPES = {".js": "text/javascript; charset=utf-8", ".json": "application/json"}

PERMISSIONS_POLICY = ", ".join(
    f"{feature}=()"
    for feature in (
        "accelerometer", "autoplay", "camera", "display-capture", "encrypted-media", "fullscreen",
        "geolocation", "gyroscope", "magnetometer", "microphone", "midi", "payment",
        "picture-in-picture", "publickey-credentials-get", "screen-wake-lock", "serial", "usb",
        "xr-spatial-tracking",
    )
)


def player_csp(nonce: str, app_origin: str) -> str:
    return (
        "default-src 'none'; "
        f"script-src 'self' 'nonce-{nonce}' blob: 'wasm-unsafe-eval' 'unsafe-eval'; "
        "worker-src blob:; connect-src 'self' blob:; img-src 'self' data: blob:; "
        f"style-src 'self' 'nonce-{nonce}'; frame-ancestors {app_origin}; "
        "base-uri 'none'; form-action 'none'; object-src 'none'"
    )


class PlayerHeadersMiddleware:
    """Headers em toda resposta (inclusive 404/405), limite de URL e só GET/HEAD."""

    def __init__(self, app: ASGIApp, app_origin: str) -> None:
        self.app = app
        self.app_origin = app_origin

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return

        nonce = secrets.token_urlsafe(16)
        scope.setdefault("state", {})["csp_nonce"] = nonce

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = player_csp(nonce, self.app_origin)
                headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = PERMISSIONS_POLICY
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        raw_path = scope.get("raw_path") or scope["path"].encode()
        if len(raw_path) > MAX_PATH or len(scope.get("query_string", b"")) > MAX_PATH:
            await JSONResponse({"detail": "URL muito longa"}, status_code=414)(scope, receive, send_with_headers)
            return
        if scope["method"] not in ("GET", "HEAD"):
            response = JSONResponse({"detail": "Método não permitido"}, status_code=405, headers={"Allow": "GET, HEAD"})
            await response(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)


def _load_page() -> str:
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    if NONCE_PLACEHOLDER not in page or ORIGIN_PLACEHOLDER not in page:
        raise RuntimeError("static/index.html sem os placeholders de nonce e de origem")
    return page


def _verify_target(target_dir: Path) -> dict[str, str]:
    """Os 5 arquivos do build conferidos por SHA-256. Devolve os nomes servidos."""
    try:
        safe_load.verify_checksums(target_dir, PLAYER_MANIFEST)
    except safe_load.ChecksumError as exc:
        raise RuntimeError(f"Build do player inválido: {exc}") from exc
    return {name: TARGET_TYPES.get(Path(name).suffix, "application/octet-stream") for name in safe_load.read_manifest(PLAYER_MANIFEST)}


def create_player_app(settings: PlayerSettings | None = None, bundle_index: dict[str, str] | None = None) -> FastAPI:
    settings = settings or get_player_settings()
    page = _load_page()
    target_files = _verify_target(settings.PLAYER_TARGET_DIR)
    if not settings.PLAYER_BUNDLES_DIR.is_dir():
        raise RuntimeError("Pasta dos sinais não encontrada (rode scripts.fetch_models)")
    index = bundle_index if bundle_index is not None else registry.load_bundle_index()
    page = page.replace(ORIGIN_PLACEHOLDER, html.escape(settings.PLAYER_APP_ORIGIN, quote=True))

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info("Player pronto: %d sinais, app em %s", len(index), settings.PLAYER_APP_ORIGIN)
        yield

    app = FastAPI(title="Sinalume player", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def player_page(request: Request) -> HTMLResponse:
        nonce = request.scope["state"]["csp_nonce"]
        return HTMLResponse(page.replace(NONCE_PLACEHOLDER, nonce), headers={"Cache-Control": "no-store"})

    @app.api_route("/static/player.js", methods=["GET", "HEAD"], include_in_schema=False)
    async def player_script() -> FileResponse:
        return FileResponse(STATIC_DIR / "player.js", media_type="text/javascript; charset=utf-8",
                            headers={"Cache-Control": "no-store"})

    @app.api_route("/target/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def target(name: str) -> Response:
        media_type = target_files.get(name)
        if media_type is None:
            return JSONResponse({"detail": "Não encontrado"}, status_code=404)
        # Build com commit fixado: pode ficar em cache.
        return FileResponse(settings.PLAYER_TARGET_DIR / name, media_type=media_type,
                            headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.api_route("/bundles/BR/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def bundle(name: str) -> Response:
        # O caminho no disco vem só do manifesto, nunca do texto da URL.
        exact = index.get(unicodedata.normalize("NFC", name)) if len(name.encode()) <= MAX_SIGN_BYTES else None
        path = settings.PLAYER_BUNDLES_DIR / exact if exact else None
        if path is None or not path.is_file():
            return JSONResponse({"detail": "Não encontrado"}, status_code=404)
        # no-store: o navegador não guarda quais palavras foram sinalizadas.
        return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    app.add_middleware(PlayerHeadersMiddleware, app_origin=settings.PLAYER_APP_ORIGIN)
    return app
