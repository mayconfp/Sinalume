"""O docs/security.md e o código continuam batendo (ver docs/architecture.md).

Os valores vêm do código de verdade (funções de CSP e respostas de teste da API, do build e do player)
e precisam aparecer no documento. A seção "Pendências conhecidas" também é conferida contra o CI e o código.
"""

from pathlib import Path

import pytest

from src.core.config import Settings
from src.main import api_csp, docs_csp
from src.player_server.app import player_csp
from src.web.frontend import app_csp, worker_csp
from tests.test_frontend_build import dist, web  # noqa: F401 (fixtures)
from tests.test_player_server import fake_player, player  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parents[2]
SECURITY_DOC = ROOT / "docs" / "security.md"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
NPMRC = ROOT / "frontend" / ".npmrc"
BACKEND_SRC = ROOT / "backend" / "src"

PLAYER_EXCEPTION = "**Exceção do `unsafe-eval`, só no player do avatar.**"
WORKER_EXCEPTION = "**Exceção do `wasm-unsafe-eval`, só no worker dos sinais.**"
PENDING_TITLE = "## Pendências conhecidas"


def doc() -> str:
    return SECURITY_DOC.read_text(encoding="utf-8")


def table_row(text: str, header: str) -> list[str]:
    """Células da linha da tabela de headers que começa com `header` (API, app, player)."""
    for line in text.splitlines():
        if line.startswith(f"| {header} |"):
            return [cell.strip() for cell in line.strip().strip("|").split("|")][1:]
    raise AssertionError(f"linha {header} não está na tabela de headers do security.md")


def pending_section(text: str) -> str:
    assert PENDING_TITLE in text, "o security.md não tem a seção de pendências conhecidas"
    return text.split(PENDING_TITLE, 1)[1].split("\n## ", 1)[0]


def check_player_exception(text: str) -> None:
    assert PLAYER_EXCEPTION in text, "a exceção do unsafe-eval do player sumiu do security.md"
    assert "docs/adr/004-avatar-vlibras-em-origem-isolada.md" in text


def check_worker_exception(text: str) -> None:
    assert WORKER_EXCEPTION in text, "a exceção do wasm-unsafe-eval do worker sumiu do security.md"
    assert f"`{worker_csp()}`" in " ".join(text.split()), "o CSP do worker no security.md não bate com o código"
    assert "docs/machine-learning.md" in text


def check_pending(name: str, listed: bool, implemented: bool) -> None:
    """Falha se a pendência foi feita e continua na lista, ou se saiu da lista sem ter sido feita."""
    if implemented:
        assert not listed, f"{name} já foi implementado: tire da seção de pendências conhecidas"
    else:
        assert listed, f"{name} ainda não foi implementado: precisa continuar nas pendências conhecidas"


# --- CSP --------------------------------------------------------------------------------------------


def test_csp_da_api_do_app_e_do_docs_sem_unsafe():
    for csp in (api_csp("n"), app_csp("n", "http://127.0.0.1:8001"), docs_csp("n")):
        assert "unsafe" not in csp, csp


def test_unsafe_eval_so_no_player_e_documentado():
    assert "'unsafe-eval'" in player_csp("n", "http://localhost:8000")
    check_player_exception(doc())


def test_wasm_unsafe_eval_so_no_worker_e_documentado():
    csp = worker_csp()
    assert "'wasm-unsafe-eval'" in csp and "'unsafe-eval'" not in csp and "unsafe-inline" not in csp
    assert "wasm-unsafe-eval" not in app_csp("n", "http://localhost:8001")
    check_worker_exception(doc())


def test_o_teste_da_excecao_do_worker_detecta_o_documento_sem_ela():
    with pytest.raises(AssertionError, match="wasm-unsafe-eval"):
        check_worker_exception(doc().replace(WORKER_EXCEPTION, ""))


def test_o_teste_da_excecao_detecta_o_documento_sem_ela():
    with pytest.raises(AssertionError, match="exceção do unsafe-eval"):
        check_player_exception(doc().replace(PLAYER_EXCEPTION, ""))


# --- Headers servidos x documento -------------------------------------------------------------------


async def test_headers_da_api_estao_no_documento(client):
    headers = (await client.get("/healthz")).headers
    text = doc()
    assert f"`Strict-Transport-Security: {headers['strict-transport-security']}`" in text
    assert table_row(text, "`Referrer-Policy`")[0] == f"`{headers['referrer-policy']}`"
    assert headers["permissions-policy"].startswith("camera=(self), microphone=(self)")
    assert "`camera=(self), microphone=(self)`" in table_row(text, "`Permissions-Policy`")[0]
    assert headers["x-frame-options"] == "DENY"
    assert "`X-Frame-Options: DENY`" in table_row(text, "Moldura")[0]


async def test_referrer_do_app_esta_no_documento(web):  # noqa: F811
    headers = (await web.get("/")).headers
    assert table_row(doc(), "`Referrer-Policy`")[1] == f"`{headers['referrer-policy']}`"


async def test_headers_do_player_estao_no_documento(player):  # noqa: F811
    headers = (await player.get("/")).headers
    text = doc()
    assert table_row(text, "`Referrer-Policy`")[2] == f"`{headers['referrer-policy']}`"
    # Player: todas as permissões desligadas e sem X-Frame-Options (é embutido pelo app).
    assert all(item.strip().endswith("=()") for item in headers["permissions-policy"].split(","))
    assert table_row(text, "`Permissions-Policy`")[2] == "todos desligados"
    assert "x-frame-options" not in headers
    assert "sem `X-Frame-Options`" in table_row(text, "Moldura")[2]


# --- Auth e cadeia de suprimentos ---------------------------------------------------------------------


def test_tempo_minimo_do_auth_documentado_e_configuravel():
    assert "`AUTH_MIN_RESPONSE_MS`" in doc()
    assert "AUTH_MIN_RESPONSE_MS" in Settings.model_fields


def test_cadeia_de_suprimentos_documentada_esta_no_ci():
    ci = CI_WORKFLOW.read_text(encoding="utf-8")
    for command in ("pip-audit", "npm ci --ignore-scripts", "npm audit signatures"):
        assert command in ci, command
        assert command in doc(), command
    assert "ignore-scripts=true" in NPMRC.read_text(encoding="utf-8").splitlines()


# --- Pendências conhecidas ---------------------------------------------------------------------------


def _uses_in_backend(name: str) -> bool:
    return any(name in path.read_text(encoding="utf-8") for path in BACKEND_SRC.rglob("*.py"))


def _has_deploy() -> bool:
    """Há deploy quando algum workflow do GitHub tem um job ou passo de deploy."""
    workflows = ROOT / ".github" / "workflows"
    return any("deploy" in path.read_text(encoding="utf-8").lower() for path in workflows.glob("*.y*ml"))


@pytest.mark.parametrize(
    ("name", "implemented"),
    [
        ("semgrep", lambda: "semgrep" in CI_WORKFLOW.read_text(encoding="utf-8")),
        ("trivy", lambda: "trivy" in CI_WORKFLOW.read_text(encoding="utf-8")),
        ("DATA_RETENTION_DAYS", lambda: _uses_in_backend("DATA_RETENTION_DAYS")),
        ("docs/resposta-vazamento.md", lambda: (ROOT / "docs" / "resposta-vazamento.md").exists()),
        ("valem a partir do item 10", _has_deploy),
        (
            "Fontes e licenças no `modelo.json`",
            lambda: '"licencas"' in (ROOT / "training" / "src" / "treino" / "treinar.py").read_text(encoding="utf-8"),
        ),
    ],
)
def test_pendencias_verificaveis_batem_com_o_ci_e_o_codigo(name, implemented):
    check_pending(name, name in pending_section(doc()), implemented())


def test_alertas_continuam_listados_sem_checagem_automatica():
    """Não há sinal no código ou no CI para saber se os alertas existem. Quando forem feitos, tire-os
    das pendências e apague este teste."""
    assert "Alertas de picos de 401/403 e de gasto com LLM" in pending_section(doc())


@pytest.mark.parametrize(("listed", "implemented"), [(True, True), (False, False)])
def test_o_teste_das_pendencias_detecta_lista_desatualizada(listed, implemented):
    with pytest.raises(AssertionError):
        check_pending("exemplo", listed, implemented)
