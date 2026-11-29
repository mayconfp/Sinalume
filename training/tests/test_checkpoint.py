"""Checkpoint da GRU (fase 10): safetensors e JSON, nada de .pt nem pickle, e a retomada dá o mesmo modelo."""

import json

import numpy as np
import pytest
import torch
from safetensors.torch import load_file

from tests.test_treino import dados_falsos
from treino.modelos import (
    CHECKPOINT,
    CHECKPOINT_JSON,
    ClassificadorGRU,
    carregar_pesos,
    prever_proba,
    salvar_pesos,
    treinar_gru,
)
from treino.normalizar import N_ATRIBUTOS, N_QUADROS
from treino.rotulos import NENHUM

SEM_LOG = {"log": lambda *_: None}


def estados_iguais(a, b):
    sa, sb = a.state_dict(), b.state_dict()
    return sa.keys() == sb.keys() and all(torch.equal(sa[k], sb[k]) for k in sa)


def test_retomar_do_checkpoint_da_o_mesmo_treino_que_sem_parar(tmp_path):
    x, y = dados_falsos(n_por_classe=6)
    direto, parado = tmp_path / "direto", tmp_path / "parado"
    m1 = treinar_gru(x, y, x, y, 3, seed=1, epocas=4, paciencia=10, checkpoint=direto, **SEM_LOG)
    treinar_gru(x, y, x, y, 3, seed=1, epocas=2, paciencia=10, checkpoint=parado, **SEM_LOG)  # "parou" na época 2
    assert json.loads((parado / CHECKPOINT_JSON).read_text(encoding="utf-8"))["proxima_epoca"] == 2
    m2 = treinar_gru(x, y, x, y, 3, seed=1, epocas=4, paciencia=10, checkpoint=parado, retomar=True, **SEM_LOG)
    assert estados_iguais(m1, m2)
    # O estado inteiro da última época (pesos, otimizador e geradores) é o mesmo, bit a bit.
    a, b = load_file(direto / CHECKPOINT), load_file(parado / CHECKPOINT)
    assert a.keys() == b.keys() and any(k.startswith("otim.") for k in a)
    assert all(torch.equal(a[k], b[k]) for k in a)
    assert sorted(p.name for p in parado.iterdir()) == sorted([CHECKPOINT, CHECKPOINT_JSON])  # sem .pt nem pickle


def test_checkpoint_de_outra_semente_ou_de_outra_epoca_e_recusado(tmp_path):
    x, y = dados_falsos(n_por_classe=4)
    ck = tmp_path / "ck"
    treinar_gru(x, y, x, y, 3, seed=1, epocas=1, checkpoint=ck, **SEM_LOG)
    with pytest.raises(ValueError, match="semente"):
        treinar_gru(x, y, x, y, 3, seed=2, epocas=2, checkpoint=ck, retomar=True, **SEM_LOG)
    meta = json.loads((ck / CHECKPOINT_JSON).read_text(encoding="utf-8"))
    meta["proxima_epoca"] = 7
    (ck / CHECKPOINT_JSON).write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(ValueError, match="épocas diferentes"):
        treinar_gru(x, y, x, y, 3, seed=1, epocas=2, checkpoint=ck, retomar=True, **SEM_LOG)


def test_checkpoint_com_zeros_de_uma_gravacao_interrompida_da_erro_claro(tmp_path):
    # Desligamento no meio da gravação: o Windows deixou o checkpoint.json só com zeros.
    x, y = dados_falsos(n_por_classe=4)
    ck = tmp_path / "ck"
    treinar_gru(x, y, x, y, 3, seed=1, epocas=1, checkpoint=ck, **SEM_LOG)
    (ck / CHECKPOINT_JSON).write_bytes(b"\x00" * 710)
    with pytest.raises(ValueError, match="ilegível"):
        treinar_gru(x, y, x, y, 3, seed=1, epocas=2, checkpoint=ck, retomar=True, **SEM_LOG)
    (ck / CHECKPOINT_JSON).write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="outro treino"):
        treinar_gru(x, y, x, y, 3, seed=1, epocas=2, checkpoint=ck, retomar=True, **SEM_LOG)
    assert not list(ck.glob("*.tmp"))  # nada de temporário largado

def test_gru_com_rosto_tem_154_atributos_e_recarrega(tmp_path):
    torch.manual_seed(0)
    n = N_ATRIBUTOS + 53
    modelo = ClassificadorGRU(4, n_atributos=n).eval()
    x = np.random.default_rng(0).normal(size=(3, N_QUADROS, n)).astype(np.float32)
    salvar_pesos(modelo, tmp_path, {"classes": ["A", "B", "C", NENHUM]})
    recarregado, meta = carregar_pesos(tmp_path)
    assert meta["arquitetura"]["n_atributos"] == 154
    assert np.allclose(prever_proba(modelo, x), prever_proba(recarregado, x), atol=1e-6)
