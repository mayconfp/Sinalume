"""Servidor do player (origem isolada do avatar). Build e sinais falsos: o CI não tem os reais."""

import hashlib
import re
import unicodedata
from pathlib import Path

import httpx
import pytest

from src.module.gloss.normalize import GLOSS_ALPHABET
from src.player_server import app as player_app
from src.player_server.config import PlayerSettings

APP_ORIGIN = "http://localhost:5173"
TARGET_FILES = {
    "UnityLoader.js": b"// loader",
    "playerweb.json": b'{"dataUrl": "playerweb.data.unityweb"}',
    "playerweb.data.unityweb": b"data",
    "playerweb.wasm.code.unityweb": b"code",
    "playerweb.wasm.framework.unityweb": b"framework",
}
NFD_NAME = unicodedata.normalize("NFD", "HIGIÊNICO")
BUNDLES = {"EU": b"bundle-eu", "[PONTO]": b"bundle-ponto", NFD_NAME: b"bundle-higienico"}
REAL_TARGET = Path(__file__).resolve().parents[1] / "models" / "vlibras-player-webjs-5389767"
REAL_BUNDLES = Path(__file__).resolve().parents[1] / "models" / "vlibras-bundles-2018.3.1" / "BR"


def _write_target(directory: Path) -> Path:
    directory.mkdir(parents=True)
    lines = []
    for name, content in TARGET_FILES.items():
        (directory / name).write_bytes(content)
        lines.append(f"{hashlib.sha256(content).hexdigest()} *{name}")
    manifest = directory.parent / "player.sha256"
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


@pytest.fixture
def fake_player(tmp_path, monkeypatch):
    target = tmp_path / "target"
    monkeypatch.setattr(player_app, "PLAYER_MANIFEST", _write_target(target))
    bundles = tmp_path / "BR"
    bundles.mkdir()
    for name, content in BUNDLES.items():
        (bundles / name).write_bytes(content)
    index = {unicodedata.normalize("NFC", name): name for name in BUNDLES}
    settings = PlayerSettings(_env_file=None, PLAYER_APP_ORIGIN=APP_ORIGIN, PLAYER_TARGET_DIR=target,
                              PLAYER_BUNDLES_DIR=bundles)  # type: ignore[call-arg]
    return settings, index


@pytest.fixture
async def player(fake_player):
    settings, index = fake_player
    app = player_app.create_player_app(settings, bundle_index=index)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8001") as client:
        yield client


def nonce_of(csp: str) -> str:
    match = re.search(r"'nonce-([A-Za-z0-9_-]+)'", csp)
    assert match, csp
    return match.group(1)


def assert_player_headers(response: httpx.Response) -> None:
    csp = response.headers["content-security-policy"]
    assert "'unsafe-eval'" in csp and "'wasm-unsafe-eval'" in csp
    assert f"frame-ancestors {APP_ORIGIN}" in csp
    assert "unsafe-inline" not in csp
    assert "default-src 'none'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    policy = response.headers["permissions-policy"]
    assert "microphone=()" in policy and "camera=()" in policy
    assert "x-frame-options" not in response.headers  # frame-ancestors restrito ao app
    assert "set-cookie" not in response.headers


# --- página -----------------------------------------------------------------------------------------


async def test_pagina_com_nonce_e_origem_do_app(player):
    first = await player.get("/")
    second = await player.get("/")
    assert first.status_code == 200
    assert_player_headers(first)
    nonce = nonce_of(first.headers["content-security-policy"])
    assert f'nonce="{nonce}"' in first.text
    assert "__CSP_NONCE__" not in first.text
    assert f'content="{APP_ORIGIN}"' in first.text
    assert nonce != nonce_of(second.headers["content-security-policy"])
    assert first.headers["cache-control"] == "no-store"


async def test_script_da_ponte(player):
    response = await player.get("/static/player.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert_player_headers(response)


# --- build Unity --------------------------------------------------------------------------------------


async def test_build_so_pelos_nomes_do_manifesto(player):
    for name, content in TARGET_FILES.items():
        response = await player.get(f"/target/{name}")
        assert response.status_code == 200, name
        assert response.content == content
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    for name in ("outro.js", "..%2Fplayer.sha256", "UnityLoader.js.bak", "%2e%2e"):
        assert (await player.get(f"/target/{name}")).status_code == 404, name


def test_build_com_checksum_errado_impede_o_startup(fake_player):
    settings, index = fake_player
    (settings.PLAYER_TARGET_DIR / "playerweb.data.unityweb").write_bytes(b"adulterado")
    with pytest.raises(RuntimeError, match="Build do player inválido"):
        player_app.create_player_app(settings, bundle_index=index)


def test_sem_a_pasta_dos_sinais_nao_sobe(fake_player, tmp_path):
    settings, index = fake_player
    settings = settings.model_copy(update={"PLAYER_BUNDLES_DIR": tmp_path / "nada"})
    with pytest.raises(RuntimeError, match="sinais"):
        player_app.create_player_app(settings, bundle_index=index)


# --- sinais -------------------------------------------------------------------------------------------


async def test_sinal_pelo_nome_do_indice_sem_cache(player):
    response = await player.get("/bundles/BR/EU")
    assert response.status_code == 200
    assert response.content == BUNDLES["EU"]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "application/octet-stream"
    assert_player_headers(response)
    assert (await player.get("/bundles/BR/%5BPONTO%5D")).content == BUNDLES["[PONTO]"]


@pytest.mark.parametrize("requested", ["HIGIÊNICO", NFD_NAME])
async def test_nome_nfc_ou_nfd_chega_ao_mesmo_arquivo(player, requested):
    response = await player.get(f"/bundles/BR/{requested}")
    assert response.status_code == 200
    assert response.content == BUNDLES[NFD_NAME]


@pytest.mark.parametrize(
    "path",
    [
        "/bundles/BR/XYZFOOBARBAZ",
        "/bundles/BR/..%2F..%2Ftarget%2FUnityLoader.js",
        "/bundles/BR/%2e%2e",
        "/bundles/BR/..",
        "/bundles/BR/EU%00",
        "/bundles/BR/eu",
        "/bundles/MS/EU",
        "/bundles/BR/" + "A" * 421,
    ],
)
async def test_nome_fora_do_indice_404(player, path):
    response = await player.get(path)
    assert response.status_code in (404, 414)
    assert b"bundle" not in response.content


async def test_url_longa_414(player):
    response = await player.get("/bundles/BR/" + "A" * 600)
    assert response.status_code == 414
    assert_player_headers(response)


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def test_so_get_e_head(player, method):
    response = await player.request(method, "/bundles/BR/EU")
    assert response.status_code == 405
    assert_player_headers(response)


async def test_cookies_enviados_sao_ignorados(player):
    response = await player.get("/", headers={"Cookie": "__Host-sl_csrf=segredo"})
    assert response.status_code == 200
    assert "segredo" not in response.text
    assert "set-cookie" not in response.headers


# --- configuração ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "origin",
    ["*", "http://localhost:5173/", "http://localhost:5173/falar", "javascript:alert(1)", "localhost:5173",
     "http://evil.com\"><script>", "https://a.com,https://b.com"],
)
def test_origem_do_app_invalida_e_recusada(origin):
    with pytest.raises(ValueError):
        PlayerSettings(_env_file=None, PLAYER_APP_ORIGIN=origin)  # type: ignore[call-arg]


# --- ponte (player.js) ------------------------------------------------------------------------------------

PLAYER_JS = (player_app.STATIC_DIR / "player.js").read_text(encoding="utf-8")


def test_ponte_usa_o_mesmo_alfabeto_do_backend():
    match = re.search(r'var GLOSS_ALPHABET = "([^"]+)";', PLAYER_JS)
    assert match
    assert set(match.group(1)) == set(GLOSS_ALPHABET)


def test_ponte_nunca_responde_para_qualquer_origem_nem_registra_no_console():
    assert re.search(r"postMessage\([^)]*[\"']\*[\"']", PLAYER_JS) is None
    assert "console." not in PLAYER_JS
    assert "event.origin !== appOrigin || event.source !== window.parent" in PLAYER_JS
    # Sinais fora do cache do Unity e saída do Unity silenciada.
    assert "default" not in PLAYER_JS.split("var cacheControl")[1].split("unity =")[0]
    assert "print: function () {}" in PLAYER_JS and "printErr: function () {}" in PLAYER_JS


# --- build real (só com os arquivos baixados) ----------------------------------------------------------------


@pytest.mark.skipif(not (REAL_TARGET.is_dir() and REAL_BUNDLES.is_dir()), reason="build do player e sinais não baixados")
async def test_build_real_confere_e_serve():
    settings = PlayerSettings(_env_file=None, PLAYER_APP_ORIGIN=APP_ORIGIN)  # type: ignore[call-arg]
    app = player_app.create_player_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8001") as client:
        assert (await client.get("/target/UnityLoader.js")).status_code == 200
        assert (await client.get("/bundles/BR/HIGIÊNICO")).status_code == 200
        assert (await client.get("/bundles/BR/EU")).status_code == 200


async def test_head_responde_sem_corpo(player):
    for path in ("/", "/bundles/BR/EU", "/target/UnityLoader.js"):
        response = await player.head(path)
        assert response.status_code == 200, path
        assert response.content == b""
        assert_player_headers(response)
