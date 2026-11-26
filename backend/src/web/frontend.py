"""Build do front servido pela própria API (ver docs/architecture.md).

- Mesma origem que a API: cookies `__Host-` e `Path=/auth` funcionam sem proxy, e o IP do cliente
  chega certo ao rate limit.
- `index.html` com o nonce da requisição (o mesmo do SecurityMiddleware) e o CSP do app, com
  Trusted Types. Rotas do app numa lista fechada; nada de "catch-all".
- `/assets/`: só os arquivos que existem no build (lidos no startup), com cache longo (nome com hash).
- O startup falha se o build não tiver os placeholders ou se tiver source maps.
"""

import html
import logging
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

logger = logging.getLogger("src.web")

NONCE_PLACEHOLDER = "__CSP_NONCE__"
PLAYER_ORIGIN_PLACEHOLDER = "__PLAYER_ORIGIN__"
APP_ROUTES = (
    "/",
    "/entrar",
    "/cadastro",
    "/verificar-email",
    "/falar",
    "/termos",
    "/creditos",
    "/esqueci-a-senha",
    "/redefinir-senha",
    "/conta/seguranca",
)
ASSET_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
ASSET_CACHE = "public, max-age=31536000, immutable"


class FrontendBuildError(RuntimeError):
    pass


def app_csp(nonce: str, player_origin: str) -> str:
    return (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}'; "
        f"style-src 'self' 'nonce-{nonce}'; "
        "font-src 'self'; img-src 'self'; connect-src 'self'; "
        f"frame-src {player_origin}; "
        "media-src 'none'; worker-src 'none'; manifest-src 'none'; object-src 'none'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
        "require-trusted-types-for 'script'; trusted-types 'none'"
    )


@dataclass(frozen=True)
class FrontendBuild:
    index_html: str
    assets: dict[str, tuple[Path, str]]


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


def mount_frontend(app: FastAPI, dist_dir: Path, player_origin: str) -> None:
    build = load_build(dist_dir, player_origin)

    async def index(request: Request) -> HTMLResponse:
        nonce = request.state.csp_nonce
        return HTMLResponse(
            build.index_html.replace(NONCE_PLACEHOLDER, nonce),
            headers={
                "Content-Security-Policy": app_csp(nonce, player_origin),
                # Nada vai para sites externos; o Referer continua nas chamadas à própria API.
                "Referrer-Policy": "same-origin",
                "Cache-Control": "no-store",
            },
        )

    for route in APP_ROUTES:
        app.add_api_route(route, index, methods=["GET", "HEAD"], include_in_schema=False)

    @app.api_route("/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def asset(name: str) -> Response:
        item = build.assets.get(name)
        if item is None:
            return JSONResponse({"detail": "Recurso não encontrado"}, status_code=404)
        path, media_type = item
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": ASSET_CACHE})

    logger.info("Front servido pela API: %d rotas, %d arquivos", len(APP_ROUTES), len(build.assets))
