"""Build do front servido pela própria API (ver docs/architecture.md).

- Mesma origem que a API: cookies `__Host-` e `Path=/auth` funcionam sem proxy, e o IP do cliente
  chega certo ao rate limit.
- `index.html` com o nonce da requisição (o mesmo do SecurityMiddleware) e o CSP do app, com
  Trusted Types. Rotas do app numa lista fechada; nada de "catch-all".
- `/assets/`: só os arquivos que existem no build (lidos no startup), com cache longo (nome com hash).
- O startup falha se o build não tiver os placeholders ou se tiver source maps.
- Sinais (docs/machine-learning.md): o worker do MediaPipe (`assets/signs-worker-<hash>.js`) recebe um CSP
  próprio, o único com `'wasm-unsafe-eval'`; os `.task` do MediaPipe (os mesmos do treino) saem de
  `/assets/mediapipe/<sha256>/<nome>`, conferidos pelo SHA-256 no startup.
"""

import html
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from src.ml import safe_load

logger = logging.getLogger("src.web")

NONCE_PLACEHOLDER = "__CSP_NONCE__"
PLAYER_ORIGIN_PLACEHOLDER = "__PLAYER_ORIGIN__"
APP_ROUTES = (
    "/",
    "/entrar",
    "/cadastro",
    "/verificar-email",
    "/conversa",
    "/falar",
    "/sinalizar",
    "/sinais",
    "/termos",
    "/privacidade",
    "/creditos",
    "/sobre",
    "/esqueci-a-senha",
    "/redefinir-senha",
    "/conta",
    "/conta/seguranca",
    "/chamada",
    "/chamada/entrar",
)
ASSET_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".wasm": "application/wasm",
}
ASSET_CACHE = "public, max-age=31536000, immutable"
MEDIAPIPE_MANIFEST = safe_load.CHECKSUMS_DIR / "mediapipe-tasks.sha256"
# O worker do MediaPipe: única resposta com 'wasm-unsafe-eval' (compilar o WebAssembly), nunca 'unsafe-eval'.
SIGNS_WORKER = re.compile(r"signs-worker-[A-Za-z0-9_-]{8,}\.js")


class FrontendBuildError(RuntimeError):
    pass


def app_csp(nonce: str, player_origin: str, livekit_origins: tuple[str, ...] = ()) -> str:
    # A videochamada fala só com o servidor do LiveKit configurado (wss e https da mesma origem).
    connect = " ".join(("'self'", *livekit_origins))
    return (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}'; "
        f"style-src 'self' 'nonce-{nonce}'; "
        "font-src 'self'; img-src 'self'; "
        f"connect-src {connect}; "
        f"frame-src {player_origin}; "
        "media-src 'none'; worker-src 'self'; manifest-src 'none'; object-src 'none'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
        # Uma política só, para a URL do worker do build (src/signs/trustedWorker.ts)
        "require-trusted-types-for 'script'; trusted-types signs-worker"
    )


def worker_csp() -> str:
    """CSP do worker do MediaPipe (docs/machine-learning.md). Sem DOM, sem cookies, sem rede externa."""
    return "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; base-uri 'none'"


@dataclass(frozen=True)
class FrontendBuild:
    index_html: str
    assets: dict[str, tuple[Path, str]]


def load_mediapipe(model_dir: Path, manifest: Path | None = None) -> dict[tuple[str, str], Path]:
    """(sha256, nome) → arquivo, com o SHA-256 conferido. Falta ou diferença impede o startup."""
    manifest = manifest or MEDIAPIPE_MANIFEST
    try:
        expected = safe_load.read_manifest(manifest)
        safe_load.verify_checksums(model_dir, manifest)
    except (OSError, safe_load.ChecksumError) as exc:
        raise FrontendBuildError(f"modelos do MediaPipe: {exc}") from exc
    return {(digest, name): model_dir / name for name, digest in expected.items()}


def load_build(dist_dir: Path, player_origin: str) -> FrontendBuild:
    index_path = dist_dir / "index.html"
    if not index_path.is_file():
        raise FrontendBuildError("index.html não encontrado no build")
    page = index_path.read_text(encoding="utf-8")
    if NONCE_PLACEHOLDER not in page or PLAYER_ORIGIN_PLACEHOLDER not in page:
        raise FrontendBuildError("index.html sem os placeholders de nonce e de origem do player")

    assets: dict[str, tuple[Path, str]] = {}
    assets_dir = dist_dir / "assets"
    for path in sorted(dist_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix == ".map":
            raise FrontendBuildError("o build tem source maps (.map)")
        if path.suffix in (".js", ".css", ".html") and b"sourceMappingURL" in path.read_bytes():
            raise FrontendBuildError("o build referencia source maps (sourceMappingURL)")
        if path.parent == assets_dir:
            media_type = ASSET_TYPES.get(path.suffix)
            if media_type is None:
                raise FrontendBuildError(f"tipo de arquivo não esperado no build: {path.suffix}")
            assets[path.name] = (path, media_type)

    page = page.replace(PLAYER_ORIGIN_PLACEHOLDER, html.escape(player_origin, quote=True))
    return FrontendBuild(index_html=page, assets=assets)


def mount_frontend(
    app: FastAPI, dist_dir: Path, player_origin: str, mediapipe_dir: Path, livekit_origins: tuple[str, ...] = ()
) -> None:
    build = load_build(dist_dir, player_origin)
    mediapipe = load_mediapipe(mediapipe_dir)

    async def index(request: Request) -> HTMLResponse:
        nonce = request.state.csp_nonce
        return HTMLResponse(
            build.index_html.replace(NONCE_PLACEHOLDER, nonce),
            headers={
                "Content-Security-Policy": app_csp(nonce, player_origin, livekit_origins),
                # Nada vai para sites externos; o Referer continua nas chamadas à própria API.
                "Referrer-Policy": "same-origin",
                "Cache-Control": "no-store",
            },
        )

    for route in APP_ROUTES:
        app.add_api_route(route, index, methods=["GET", "HEAD"], include_in_schema=False)

    @app.api_route("/assets/mediapipe/{digest}/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def mediapipe_model(digest: str, name: str) -> Response:
        path = mediapipe.get((digest, name))
        if path is None:
            return JSONResponse({"detail": "Recurso não encontrado"}, status_code=404)
        # O SHA-256 está no caminho: o conteúdo nunca muda para a mesma URL.
        return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": ASSET_CACHE})

    @app.api_route("/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def asset(name: str) -> Response:
        item = build.assets.get(name)
        if item is None:
            return JSONResponse({"detail": "Recurso não encontrado"}, status_code=404)
        path, media_type = item
        headers = {"Cache-Control": ASSET_CACHE}
        if SIGNS_WORKER.fullmatch(name):
            headers["Content-Security-Policy"] = worker_csp()
        return FileResponse(path, media_type=media_type, headers=headers)

    logger.info("Front servido pela API: %d rotas, %d arquivos", len(APP_ROUTES), len(build.assets))
