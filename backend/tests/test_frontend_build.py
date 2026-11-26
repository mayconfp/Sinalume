"""Build do front servido pela API (ver docs/architecture.md) e opções do uvicorn (8.7).

O build é falso (o CI do backend não depende do front); o build real é testado pelo Playwright.
"""

import re
from pathlib import Path

import httpx
import pytest
from fastapi import Request

from scripts import run_api, run_player
from src.core.config import ConfigError, validate_critical_secrets
from src.main import create_app
from src.web.frontend import APP_ROUTES, FrontendBuildError
from tests.conftest import make_settings

PLAYER_ORIGIN = "http://127.0.0.1:8001"
INDEX = """<!doctype html><html lang="pt-BR"><head>
<meta property="csp-nonce" nonce="__CSP_NONCE__">
<meta name="sinalume-player-origin" content="__PLAYER_ORIGIN__">
<script type="module" crossorigin nonce="__CSP_NONCE__" src="/assets/index-abc123.js"></script>
<link rel="stylesheet" crossorigin nonce="__CSP_NONCE__" href="/assets/index-def456.css">
</head><body><div id="root"></div></body></html>"""


def write_build(root, index: str = INDEX, extra: dict[str, bytes] | None = None):
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(index, encoding="utf-8")
    files = {"index-abc123.js": b"console.info(1)", "index-def456.css": b"body{}", "atkinson-x.woff2": b"wOF2"}
    files.update(extra or {})
    for name, content in files.items():
        (root / "assets" / name).write_bytes(content)
    return root


@pytest.fixture
def dist(tmp_path):
    return write_build(tmp_path / "dist")


@pytest.fixture
async def web(dist):
    app = create_app(make_settings(FRONTEND_DIST_DIR=dist, PLAYER_ORIGIN=PLAYER_ORIGIN))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        yield client


def nonce_of(csp: str) -> str:
    match = re.search(r"script-src 'nonce-([A-Za-z0-9_-]+)'", csp)
    assert match, csp
    return match.group(1)


# --- index.html -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", APP_ROUTES)
async def test_rotas_do_app_com_csp_e_nonce(web, route):
    response = await web.get(route)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    csp = response.headers["content-security-policy"]
    nonce = nonce_of(csp)
    assert f'nonce="{nonce}"' in response.text
    assert "__CSP_NONCE__" not in response.text and "__PLAYER_ORIGIN__" not in response.text
    assert f'content="{PLAYER_ORIGIN}"' in response.text
    for directive in (
        "default-src 'none'",
        f"frame-src {PLAYER_ORIGIN}",
        "form-action 'none'",
        "frame-ancestors 'none'",
        "worker-src 'none'",
        "require-trusted-types-for 'script'",
        "trusted-types 'none'",
        "object-src 'none'",
        "base-uri 'none'",
    ):
        assert directive in csp, directive
    assert "unsafe" not in csp and "data:" not in csp
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert response.headers["x-frame-options"] == "DENY"
    assert "microphone=(self)" in response.headers["permissions-policy"]


async def test_nonce_muda_a_cada_requisicao(web):
    first = nonce_of((await web.get("/")).headers["content-security-policy"])
    second = nonce_of((await web.get("/")).headers["content-security-policy"])
    assert first != second


async def test_sem_rota_coringa(web):
    for path in ("/qualquer", "/falar/extra", "/index.html", "/.env", "/assets"):
        response = await web.get(path)
        assert response.status_code == 404, path
        assert response.headers["cache-control"] == "no-store"


# --- assets ------------------------------------------------------------------------------------------------


async def test_assets_do_build_com_cache_longo(web):
    response = await web.get("/assets/index-abc123.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert (await web.get("/assets/atkinson-x.woff2")).headers["content-type"] == "font/woff2"


@pytest.mark.parametrize("name", ["nada.js", "..%2Findex.html", "%2e%2e%2f.env", "index-abc123.js.map"])
async def test_asset_fora_do_build_404_sem_cache(web, name):
    response = await web.get(f"/assets/{name}")
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


# --- build inválido ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("index", "extra", "message"),
    [
        (INDEX.replace("__CSP_NONCE__", "x"), None, "placeholders"),
        (INDEX.replace("__PLAYER_ORIGIN__", "x"), None, "placeholders"),
        (INDEX, {"index-abc123.js.map": b"{}"}, "source maps"),
        (INDEX, {"chunk.js": b"//# sourceMappingURL=chunk.js.map"}, "sourceMappingURL"),
        (INDEX, {"script.php": b"x"}, "tipo de arquivo"),
    ],
)
def test_build_invalido_impede_o_startup(tmp_path, index, extra, message):
    root = write_build(tmp_path / "dist", index=index, extra=extra)
    with pytest.raises(FrontendBuildError, match=message):
        create_app(make_settings(FRONTEND_DIST_DIR=root, PLAYER_ORIGIN=PLAYER_ORIGIN))


def test_build_sem_origem_do_player_e_configuracao_invalida(dist):
    with pytest.raises(ConfigError, match="PLAYER_ORIGIN"):
        validate_critical_secrets(make_settings(FRONTEND_DIST_DIR=dist))


async def test_sem_build_configurado_a_api_nao_serve_o_front(client):
    assert (await client.get("/")).status_code == 404
    assert (await client.get("/falar")).status_code == 404


@pytest.mark.parametrize("origin", ["*", "http://127.0.0.1:8001/", "http://a.com/x", "javascript:x", "http://a.com,http://b.com"])
def test_origem_do_player_invalida(origin):
    with pytest.raises(ValueError):
        make_settings(PLAYER_ORIGIN=origin)


# --- uvicorn: header server e IP atrás de proxy (8.7) ------------------------------------------------------------


def test_api_sem_header_server_e_sem_proxy_por_padrao():
    options = run_api.uvicorn_options(make_settings(), 8000)
    assert options["host"] == "127.0.0.1"
    assert options["server_header"] is False
    assert options["proxy_headers"] is False
    assert options["forwarded_allow_ips"] == ""


def test_api_confia_so_nos_proxies_listados():
    options = run_api.uvicorn_options(make_settings(FORWARDED_ALLOW_IPS="127.0.0.1"), 8000)
    assert options["proxy_headers"] is True
    assert options["forwarded_allow_ips"] == "127.0.0.1"


@pytest.mark.parametrize("value", ["*", "não-é-ip", "127.0.0.1,*"])
def test_lista_de_proxies_invalida(value):
    with pytest.raises(ValueError):
        make_settings(FORWARDED_ALLOW_IPS=value)


def test_player_sem_header_server_e_sem_proxy():
    options = run_player.uvicorn_options(8001)
    assert options["host"] == "127.0.0.1"
    assert options["server_header"] is False and options["proxy_headers"] is False


async def _client_ip_seen(app, client_ip: str, forwarded: str | None) -> str:
    transport = httpx.ASGITransport(app=app, client=(client_ip, 50000))
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        return (await client.get("/_test/ip", headers=headers)).json()["ip"]


@pytest.fixture
def ip_app():
    app = create_app(make_settings(RATE_LIMIT_DEFAULT="1000/minute"))

    @app.get("/_test/ip")
    async def ip(request: Request) -> dict[str, str]:
        return {"ip": request.client.host if request.client else ""}

    return app


async def test_x_forwarded_for_so_vale_vindo_de_proxy_confiavel(ip_app):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    behind_proxy = ProxyHeadersMiddleware(ip_app, trusted_hosts="127.0.0.1")
    # Pelo proxy confiável, cada cliente tem o próprio IP (contadores separados no rate limit).
    assert await _client_ip_seen(behind_proxy, "127.0.0.1", "203.0.113.7") == "203.0.113.7"
    assert await _client_ip_seen(behind_proxy, "127.0.0.1", "198.51.100.9") == "198.51.100.9"
    # De quem não é o proxy, o header é ignorado (não dá para forjar o IP).
    assert await _client_ip_seen(behind_proxy, "192.0.2.50", "203.0.113.7") == "192.0.2.50"
    # Sem proxy configurado (o padrão do run_api), o header nunca vale.
    assert await _client_ip_seen(ip_app, "192.0.2.50", "203.0.113.7") == "192.0.2.50"


def test_valores_vazios_do_env_example_sao_nao_configurado():
    settings = make_settings(FRONTEND_DIST_DIR="", PLAYER_ORIGIN="", FORWARDED_ALLOW_IPS="")
    assert settings.FRONTEND_DIST_DIR is None
    assert settings.PLAYER_ORIGIN is None
    assert settings.FORWARDED_ALLOW_IPS == []


# --- Consistência com o front (frontend/src) --------------------------------------------------------------

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def test_rotas_do_app_iguais_as_do_front():
    routes_ts = (FRONTEND_DIR / "src" / "routes.ts").read_text(encoding="utf-8")
    front_routes = set(re.findall(r':\s*"(/[a-z/-]*)"', routes_ts.split("export const ROTAS")[1].split("} as const")[0]))
    assert front_routes == set(APP_ROUTES)


def test_alfabeto_de_glosa_igual_no_backend_no_player_e_no_front():
    from src.module.gloss.normalize import GLOSS_ALPHABET
    from src.player_server.app import STATIC_DIR

    front = re.search(r'GLOSS_ALPHABET = "([^"]+)"', (FRONTEND_DIR / "src" / "player" / "alphabet.ts").read_text(encoding="utf-8"))
    player = re.search(r'var GLOSS_ALPHABET = "([^"]+)"', (STATIC_DIR / "player.js").read_text(encoding="utf-8"))
    assert front and player
    assert set(front.group(1)) == set(GLOSS_ALPHABET) == set(player.group(1))


@pytest.mark.skipif(not (FRONTEND_DIR / "dist" / "index.html").is_file(), reason="build do front não gerado (npm run build)")
async def test_build_real_do_front_e_servido_pela_api():
    app = create_app(make_settings(FRONTEND_DIST_DIR=FRONTEND_DIR / "dist", PLAYER_ORIGIN=PLAYER_ORIGIN))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        page = await client.get("/falar")
        assert page.status_code == 200
        nonce = nonce_of(page.headers["content-security-policy"])
        scripts = re.findall(r'<script[^>]*src="(/assets/[^"]+)"[^>]*nonce="([^"]+)"', page.text)
        assert scripts and all(found == nonce for _, found in scripts)
        for path, _ in scripts:
            asset = await client.get(path)
            assert asset.status_code == 200
            assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"


async def test_head_nas_rotas_do_app_e_nos_assets(web):
    assert (await web.head("/falar")).status_code == 200
    assert (await web.head("/assets/index-abc123.js")).status_code == 200
