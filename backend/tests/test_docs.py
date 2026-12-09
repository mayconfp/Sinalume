"""A documentação do repositório: links internos válidos e o conjunto de avaliação da tradução legível.

- Todo documento citado em `docs/` ou em `backend/eval/` por um arquivo versionado precisa existir.
- Todo documento citado dentro de uma pasta com ponto (como `.github/`) também precisa estar versionado.
- O `scripts/eval_translation.py` lê as 40 glosas do conjunto versionado.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CAMINHO = re.compile(r"(?<![\w/.-])((?:docs|backend/eval)/[\w./-]+?\.md)\b")
PLANEJADOS = {"docs/resposta-vazamento.md"}
"""Documentos previstos nas pendências do security.md (o test_security_doc confere a lista)."""


def arquivos_versionados() -> list[str]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("sem git ou fora de um clone")
    saida = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode("utf-8")
    return [rel for rel in saida.split("\0") if rel]


def textos() -> list[tuple[str, str]]:
    out = []
    for rel in arquivos_versionados():
        p = ROOT / rel
        if not p.is_file() or p.suffix not in {".md", ".py", ".ts", ".tsx", ".mjs", ".css", ".toml", ".yml", ".json", ".js", ".example", ".sh"}:
            continue
        try:
            out.append((rel, p.read_text(encoding="utf-8")))
        except UnicodeDecodeError:
            continue
    return out


def test_caminhos_de_documentacao_citados_existem():
    faltando = set()
    for rel, texto in textos():
        for caminho in CAMINHO.findall(texto):
            if caminho not in PLANEJADOS and not (ROOT / caminho).is_file():
                faltando.add(f"{rel} → {caminho}")
    assert not faltando, sorted(faltando)


def test_links_relativos_dos_docs_existem():
    link = re.compile(r"\]\(((?!https?:|mailto:|#)[^)#\s]+)(?:#[^)]*)?\)")
    faltando = set()
    for rel, texto in textos():
        if not rel.endswith(".md"):
            continue
        base = (ROOT / rel).parent
        for alvo in link.findall(texto):
            if not (base / alvo).resolve().exists():
                faltando.add(f"{rel} → {alvo}")
    assert not faltando, sorted(faltando)


def test_caminhos_em_pastas_com_ponto_citados_estao_no_repositorio():
    versionados = set(arquivos_versionados())
    pasta_com_ponto = re.compile(r"(?<![\w/:.-])(\.[a-z][\w-]*/[\w./-]+?\.md)")
    faltando = set()
    for rel, texto in textos():
        for caminho in pasta_com_ponto.findall(texto):
            if caminho not in versionados:
                faltando.add(f"{rel} → {caminho}")
    assert not faltando, sorted(faltando)


def test_conjunto_de_avaliacao_da_traducao():
    from scripts.eval_translation import EVAL_FILE, read_eval

    assert EVAL_FILE == ROOT / "backend" / "eval" / "glosa-frase.md"
    linhas = read_eval()
    assert [linha["n"] for linha in linhas] == list(range(1, 41))
    assert all(linha["glosa"] and linha["aceitas"][0] for linha in linhas)
