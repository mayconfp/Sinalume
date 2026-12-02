"""Exportação do modelo do signs/ e o fixture de paridade da GRU (docs/machine-learning.md)."""

import json

import numpy as np
import pytest

from treino import exportar_signs, fixtures_signs
from treino.modelos import ClassificadorGRU


def m(v):
    return {"treino_vs_validacao": {"validacao": v}, "limite": 0.1}


def test_semente_pela_validacao_e_empate_na_menor():
    assert exportar_signs.escolher_semente({0: m(0.8), 1: m(0.9), 2: m(0.85)}) == 1
    assert exportar_signs.escolher_semente({3: m(0.9), 1: m(0.9), 2: m(0.7)}) == 1
    with pytest.raises(ValueError):
        exportar_signs.escolher_semente({})


def test_peso_so_de_uma_fusao():
    assert exportar_signs.peso_da_fusao({"escolhida": "fusao-0.3"}) == 0.3
    for outra in ("maos", "portao-0.7", "estreito"):
        with pytest.raises(ValueError):
            exportar_signs.peso_da_fusao({"escolhida": outra})


def test_pesos_sem_a_cabeca_adversarial():
    modelo = ClassificadorGRU(4, oculto=5, camadas=2, n_atributos=7, n_sinalizadores=3)
    p = exportar_signs.pesos(modelo)
    assert not any(k.startswith("adversario.") for k in p)
    assert {"media", "desvio", "gru.weight_ih_l0", "gru.weight_hh_l1", "saida.1.weight", "saida.1.bias"} <= set(p)
    assert all(v.dtype == np.float32 for v in p.values())


def test_ramo_estreito_nao_e_exportado():
    with pytest.raises(ValueError):
        exportar_signs.pesos(ClassificadorGRU(4, n_atributos=110, rosto_estreito=8, rosto_inicio=101))


def test_classes_diferentes_nao_sao_exportadas(tmp_path):
    with pytest.raises(ValueError):
        exportar_signs.gravar(tmp_path, ClassificadorGRU(4, n_atributos=7), ClassificadorGRU(5, n_atributos=9), {})


def test_fixture_versionado_e_o_que_o_gerador_produz(tmp_path):
    """O fixture do backend não pode ficar velho: gerado de novo, os pesos e as saídas batem."""
    fixtures_signs.gerar(tmp_path)
    atual = fixtures_signs.PASTA_GRU
    for nome in ("maos.npz", "rosto.npz"):
        with np.load(atual / nome, allow_pickle=False) as a, np.load(tmp_path / nome, allow_pickle=False) as b:
            assert sorted(a.files) == sorted(b.files)
            assert all(np.array_equal(a[k], b[k]) for k in a.files)
    assert json.loads((atual / "signs.json").read_text(encoding="utf-8")) == json.loads(
        (tmp_path / "signs.json").read_text(encoding="utf-8")
    )
    e1 = json.loads((atual / "esperado.json").read_text(encoding="utf-8"))
    e2 = json.loads((tmp_path / "esperado.json").read_text(encoding="utf-8"))
    assert np.array_equal(e1["x"], e2["x"])
    for k in ("maos", "rosto", "fusao"):
        assert np.allclose(e1[k], e2[k], atol=1e-6)
