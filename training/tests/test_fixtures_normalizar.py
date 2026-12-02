"""Os fixtures da normalização no navegador (docs/machine-learning.md) não podem ficar velhos: uma mudança no
normalizar.py sem gerar de novo (e sem ajustar o normalizar.ts) quebra este teste."""

import json

import numpy as np

from treino import fixtures_normalizar as fx


def test_constantes_ts_e_o_que_o_gerador_produz():
    # Fim de linha à parte: num clone no Windows o git pode gravar CRLF.
    atual = (fx.PASTA_FRONT / "constantes.ts").read_bytes().decode().replace("\r\n", "\n")
    assert atual == fx.constantes_ts()


def test_fixture_da_normalizacao_e_o_que_o_gerador_produz():
    atual = json.loads((fx.PASTA_FRONT / "__fixtures__" / "normalizar.json").read_text(encoding="utf-8"))
    novos = fx.gerar_casos()
    assert [c["nome"] for c in atual["casos"]] == [c["nome"] for c in novos]
    for a, b in zip(atual["casos"], novos, strict=True):
        for k in ("largura", "altura", "tempo_ms", "pontos", "rosto", "cabeca"):
            assert a[k] == b[k], (a["nome"], k)
        assert np.allclose(a["saida"], b["saida"], atol=2e-6), a["nome"]
    for a, b in zip(atual["angulos"], fx.gerar_angulos(), strict=True):
        assert a["r"] == b["r"]
        assert np.allclose(np.array(a["angulos"], dtype=float), np.array(b["angulos"], dtype=float), atol=1e-5,
                           equal_nan=True)


def test_fixture_so_tem_dado_sintetico():
    """Nenhum dado real de pessoa: as sequências vêm do gerador, com semente fixa."""
    assert fx.SEMENTE == 2026
    assert all(c[1]["largura"] in (720, 1280) for c in fx.casos())
