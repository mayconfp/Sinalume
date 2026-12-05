"""Arquivos que o código de src/ lê precisam estar no Git.

Um arquivo de dados ignorado passa em todos os testes locais (ele existe na máquina) e só quebra num
clone limpo, como o CI. Foi o que aconteceu com a lista de senhas comuns: a regra solta "data/" do
.gitignore ignorava backend/src/util/data/. `--no-index` confere a regra, mesmo que o arquivo já
esteja no Git.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from src.ml import registry
from src.util import passwords
from tests.conftest import BACKEND_DIR, PROJECT_ROOT

SRC_DIR = BACKEND_DIR / "src"
SKIP_PARTS = {"__pycache__"}

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or not (PROJECT_ROOT / ".git").exists(), reason="fora de um repositório Git"
)


def ignored(paths: list[Path]) -> list[str]:
    relative = [path.resolve().relative_to(PROJECT_ROOT).as_posix() for path in paths]
    # -z e bytes: sem conversão de fim de linha (no Windows, "\n" viraria "\r\n" no stdin) e sem aspas
    # em nomes com acento.
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin", "-z"],
        cwd=PROJECT_ROOT, input="\0".join(relative).encode("utf-8"), capture_output=True, timeout=30,
    )
    assert result.returncode in (0, 1), result.stderr  # 0: algum ignorado; 1: nenhum
    return [item for item in result.stdout.decode("utf-8").split("\0") if item]


def source_files() -> list[Path]:
    return [
        path for path in SRC_DIR.rglob("*")
        if path.is_file() and not SKIP_PARTS & set(path.relative_to(SRC_DIR).parts)
    ]


def test_nenhum_arquivo_de_src_esta_ignorado():
    files = source_files()
    data_files = [path for path in files if path.suffix != ".py"]
    assert data_files, "esperava arquivos de dados em src/ (listas, manifestos)"
    assert ignored(files) == []


def test_arquivos_lidos_pelo_codigo_existem_e_nao_estao_ignorados():
    read_by_code = [
        passwords.COMMON_PASSWORDS_FILE,
        registry.WHISPER_MANIFEST,
        registry.VLIBRAS_MANIFEST,
        registry.VLIBRAS_PACKAGE_MANIFEST,
        registry.BUNDLES_MANIFEST,
    ]
    for path in read_by_code:
        assert path.is_file(), path
    assert ignored(read_by_code) == []


def test_lista_de_senhas_comuns_carrega_sem_fim_de_linha_nas_entradas(tmp_path, monkeypatch):
    entries = passwords.common_passwords()
    assert len(entries) == 10_000
    assert not any("\r" in entry or "\n" in entry for entry in entries)
    # Mesmo que um clone grave a lista com CRLF, a leitura continua certa.
    crlf = tmp_path / "common_passwords.txt"
    crlf.write_bytes(b"1qaz2wsx3edc\r\nqazwsxedcrfv\r\n")
    monkeypatch.setattr(passwords, "COMMON_PASSWORDS_FILE", crlf)
    passwords.common_passwords.cache_clear()
    try:
        assert passwords.common_passwords() == {"1qaz2wsx3edc", "qazwsxedcrfv"}
    finally:
        passwords.common_passwords.cache_clear()


def test_dados_lidos_pelo_codigo_ficam_sempre_em_lf():
    paths = [
        passwords.COMMON_PASSWORDS_FILE.resolve().relative_to(PROJECT_ROOT).as_posix(),
        registry.BUNDLES_MANIFEST.resolve().relative_to(PROJECT_ROOT).as_posix(),
    ]
    result = subprocess.run(
        ["git", "check-attr", "eol", "--", *paths], cwd=PROJECT_ROOT, capture_output=True, encoding="utf-8", timeout=30
    )
    for line in result.stdout.splitlines():
        assert line.endswith(": eol: lf"), line


def test_o_teste_detecta_um_arquivo_ignorado():
    # Garante que a checagem funciona: o .env da raiz é ignorado de propósito.
    assert ignored([PROJECT_ROOT / ".env"]) == [".env"]


@pytest.mark.parametrize(
    "path",
    ["backend/models/whisper-large-v3-turbo/model.bin", ".env", "data/x.csv", "datasets/x", "training/data/x", "spikes/x"],
)
def test_dados_e_modelos_continuam_fora_do_git(path):
    assert ignored([PROJECT_ROOT / path]) == [path]
