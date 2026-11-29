"""Execução completa do treino (fase 10) em dados sintéticos: perfis, rosto, métricas, licenças e aviso NC."""

import json

import numpy as np
import pytest

from tests.conftest import pontos_sinteticos
from treino import manifesto
from treino.config import landmarks_dir
from treino.dados import carregar, carregar_divisao
from treino.extrair import salvar
from treino.fontes import AVISO_NC, PERFIS
from treino.landmarks import Sequencia
from treino.rotulos import Amostra
from treino.treinar import Dados, executar
from treino.modelos import classes_de

# (origem, sinal como no .npz, pessoa, detalhe, vídeo)
AMOSTRAS = [
    *[("minds", s, p, f"rep{r}", f"Sinalizador{p[-2:]}.zip/{s}{r}.mp4")
      for s in ("AZUL", "VERDE") for p in ("minds-01", "minds-11", "minds-02") for r in (1, 2)],
    *[("ifce", "BOM-DIA", p, f"R{r}", f"Bom-dia/{p}_R{r}.mp4") for p in ("ifce-01", "ifce-07", "ifce-02") for r in (1, 2)],
    *[("eqt", rot, p, f"{num}-IMG_{r}", f"eqt.zip/{num}_{rot}/{p}/IMG_{r}.mp4")
      for num, rot in (("91", "Faltar."), ("97", "Rua.")) for p in ("eqt-01", "eqt-05", "eqt-02") for r in (1, 2)],
    ("synae", "Bom dia", "synae", "20725204", "20725204/Bom dia.mp4"),
    ("synae", "Ouvinte", "synae", "20724652", "20724652/Ouvinte.mp4"),  # fora do treino: não entra
]


@pytest.fixture
def base_sintetica(base):
    rng = np.random.default_rng(0)
    sinais = sorted({s for _, s, *_ in AMOSTRAS})
    for origem, sinal, pessoa, detalhe, video in AMOSTRAS:
        p = pontos_sinteticos(60, 20, 40, seed=int(rng.integers(1000)))
        p[20:40, 7:, 0] += 0.02 * sinais.index(sinal)  # um pouco de sinal para separar as classes
        rosto = rng.uniform(0, 1, (60, 52)).astype(np.float32)
        dest = landmarks_dir(base) / origem / pessoa / f"{sinal.strip('.')}_{detalhe}.npz"
        salvar(dest, Sequencia(p, np.arange(60) * 33, 640, 480, rosto=rosto), Amostra(origem, sinal, pessoa, detalhe), video)
        manifesto.registrar(base, dest)
    return base


def dados(base, perfil, rosto):
    listed = manifesto.conferir(base)
    divisao = carregar_divisao()
    conjs = carregar(base, list(listed), divisao, rosto=rosto, fontes=set(PERFIS[perfil]))
    return Dados(conjs, classes_de(conjs["treino"].y), listed, divisao, perfil, rosto, True, base)


def test_perfil_gratuito_com_rosto_grava_licencas_aviso_nc_e_metricas(base_sintetica):
    d = dados(base_sintetica, "gratuito", rosto=True)
    assert d.classes == ["AZUL", "BOM-DIA", "FALTAR", "RUA", "VERDE", "_NENHUM"]
    assert [v.split("/")[-1] for v in d.conjs["externo"].video] == ["Bom dia.mp4"]  # Ouvinte ficou de fora
    saida = base_sintetica / "execucoes" / "x"
    m = executar(d, 0, saida, loso=True, log=lambda *_: None)

    modelo = json.loads((saida / "modelo.json").read_text(encoding="utf-8"))
    assert modelo["perfil"] == "gratuito" and modelo["fontes"] == ["minds", "ifce", "eqt"]
    assert {x["licenca"] for x in modelo["licencas"]} == {"CC-BY-4.0", "CC-BY-NC-4.0"}
    assert modelo["aviso_nc"] == AVISO_NC and modelo["n_atributos"] == 154 and modelo["rosto"] is True
    relatorio = (saida / "relatorio.md").read_text(encoding="utf-8")
    assert AVISO_NC in relatorio and "## EQT" in relatorio and "Synae (" in relatorio
    assert "Erros do EQT na base errada" in relatorio and "virando EQT" in relatorio

    salvo = json.loads((saida / "metricas.json").read_text(encoding="utf-8"))
    assert salvo["criterio"]["gru"]["amostras"] == 6  # só minds-02 e ifce-02 (teste do v3), só sinais
    assert salvo["criterio"]["gru"]["classes"] == 3
    assert set(salvo["eqt"]["por_pessoa"]) == {"eqt-02"}
    assert [s["real"] for s in salvo["synae"]] == ["BOM-DIA"]
    assert "eqt-01" in salvo["loso"]["pessoas"] and "synae-02" not in salvo["loso"]["pessoas"]
    assert m["seed"] == 0 and (saida / "checkpoint" / "checkpoint.safetensors").exists()
    assert not list(saida.rglob("*.pt")) and not list(saida.rglob("*.pkl"))


def test_perfil_cc_by_sem_eqt_e_sem_aviso(base_sintetica):
    d = dados(base_sintetica, "cc-by", rosto=False)
    assert "FALTAR" not in d.classes and not any(o == "eqt" for o in d.conjs["treino"].origem)
    saida = base_sintetica / "execucoes" / "y"
    m = executar(d, 0, saida, loso=False, log=lambda *_: None)
    modelo = json.loads((saida / "modelo.json").read_text(encoding="utf-8"))
    assert modelo["aviso_nc"] is None and modelo["n_atributos"] == 101
    assert AVISO_NC not in (saida / "relatorio.md").read_text(encoding="utf-8")
    assert m["eqt"] is None and m["loso"] is None
