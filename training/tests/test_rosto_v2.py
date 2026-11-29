"""Rosto v2 (docs/machine-learning.md): atributos do rosto, ModDrop, inversão de gradiente, cabeça
adversarial, retomada, Slovo e o critério."""

import json

import numpy as np
import pytest
import torch

from treino import rosto_v2, slovo
from treino.dados import Conjunto
from treino.landmarks import BLENDSHAPES, N_ANGULOS, N_BLENDSHAPES
from treino.modelos import (
    ClassificadorGRU,
    carregar_pesos,
    inverter_gradiente,
    lambda_da_epoca,
    moddrop,
    treinar_gru,
)
from treino.normalizar import BLENDSHAPES_ROSTO, N_ATRIBUTOS, N_ATRIBUTOS_ROSTO_V2, N_QUADROS, atributos_rosto
from treino.rotulos import NENHUM

# --- Atributos do rosto v2 ---------------------------------------------------------------------------


def test_subconjunto_tem_35_blendshapes_de_sobrancelha_bochecha_mandibula_e_boca():
    nomes = [BLENDSHAPES[i] for i in BLENDSHAPES_ROSTO]
    assert len(nomes) == 35 and N_ATRIBUTOS_ROSTO_V2 == 77
    assert all(n.startswith(("brow", "cheek", "jaw", "mouth")) for n in nomes)
    assert not any(n.startswith(("eye", "nose", "_neutral")) for n in nomes)
    assert sum(n.startswith("mouth") for n in nomes) == 23 and sum(n.startswith("brow") for n in nomes) == 5


def face(t=6):
    r = np.full((t, N_BLENDSHAPES), 0.3, np.float32)
    c = np.zeros((t, N_ANGULOS), np.float32)
    return r, c


def test_mediana_do_video_tira_o_rosto_parado():
    r, c = face()
    r[:, BLENDSHAPES_ROSTO[0]] = [0.7, 0.7, 0.7, 0.9, 0.7, 0.7]  # sobrancelha baixa de nascença + um movimento
    c[:, 0] = [10, 10, 10, 10, 30, 10]  # cabeça virada 10° o tempo todo + uma guinada
    a = atributos_rosto(r, c, np.arange(6) * 100)
    assert np.allclose(a[:, 0], [0, 0, 0, 0.2, 0, 0], atol=1e-6)  # sobrou só o movimento
    assert np.allclose(a[:, 70], [0, 0, 0, 0, 20, 0])  # guinada relativa


def test_derivadas_sao_por_segundo_pelo_timestamp():
    r, c = face(4)
    i = BLENDSHAPES_ROSTO.index(25)  # jawOpen
    r[:, 25] = [0.0, 0.1, 0.3, 0.3]
    a = atributos_rosto(r, c, np.array([0, 100, 200, 400]))
    assert np.allclose(a[:, 35 + i], [0, 1.0, 2.0, 0.0])  # 0,1 em 0,1 s = 1/s


def test_quadro_sem_rosto_fica_nan_com_indicador_0_e_derivada_0():
    r, c = face(5)
    r[2] = np.nan
    c[2] = np.nan
    a = atributos_rosto(r, c, np.arange(5) * 33)
    assert a.shape == (5, 77)
    assert np.isnan(a[2, :35]).all() and np.isnan(a[2, 70:73]).all()
    assert (a[:, 35:70][[2, 3]] == 0).all()  # sem o vizinho, sem derivada
    assert list(a[:, -1]) == [1, 1, 0, 1, 1]


def test_video_sem_rosto_nenhum_nao_quebra():
    r = np.full((4, N_BLENDSHAPES), np.nan, np.float32)
    c = np.full((4, N_ANGULOS), np.nan, np.float32)
    a = atributos_rosto(r, c, np.arange(4) * 33)
    assert (a[:, -1] == 0).all() and (np.nan_to_num(a) == 0).all()


# --- ModDrop, inversão de gradiente e λ -------------------------------------------------------------------


def test_moddrop_zera_so_o_bloco_do_rosto_na_taxa_pedida():
    x = torch.ones(4000, N_QUADROS, 178)
    y = moddrop(x, N_ATRIBUTOS, 0.5, torch.Generator().manual_seed(0))
    tirado = (y[:, :, N_ATRIBUTOS:] == 0).all(dim=(1, 2))
    assert 0.45 < tirado.float().mean() < 0.55
    assert (y[:, :, :N_ATRIBUTOS] == 1).all()  # mãos e corpo intactos
    assert ((y[~tirado, :, N_ATRIBUTOS:]) == 1).all()  # quem não sorteou fica inteiro
    assert (x == 1).all()  # não altera a entrada


def test_inversao_de_gradiente_inverte_e_escala_so_na_volta():
    x = torch.tensor([1.0, 2.0], requires_grad=True)
    y = inverter_gradiente(x, 0.3)
    assert torch.equal(y, x.detach())
    y.sum().backward()
    assert torch.allclose(x.grad, torch.tensor([-0.3, -0.3]))


def test_lambda_sobe_de_0_ate_perto_do_maximo():
    assert lambda_da_epoca(0, 0.3, 200) == 0
    vals = [lambda_da_epoca(e, 0.3, 200) for e in range(0, 200, 10)]
    assert all(a < b for a, b in zip(vals, vals[1:], strict=False))
    assert 0.29 < lambda_da_epoca(199, 0.3, 200) <= 0.3


# --- Treino com a cabeça adversarial --------------------------------------------------------------------


def dados_pequenos(n=48, f=178, seed=0):
    rng = np.random.default_rng(seed)
    y = np.arange(n) % 3
    x = rng.normal(size=(n, N_QUADROS, f)).astype(np.float32) * 0.1
    x[:, :, 0] += y[:, None]
    s = np.arange(n) % 4
    return x, y.astype(np.int64), s


def test_sem_moddrop_nem_adversario_o_treino_e_o_da_fase_11():
    x, y, s = dados_pequenos()
    a = treinar_gru(x, y, x, y, 3, seed=1, epocas=3, log=lambda *_: None)
    b = treinar_gru(x, y, x, y, 3, seed=1, epocas=3, log=lambda *_: None, sinalizadores=s, lambda_max=0.0)
    assert all(torch.equal(a.state_dict()[k], b.state_dict()[k]) for k in a.state_dict())
    assert a.adversario is None and "n_sinalizadores" not in a.config


def test_adversario_treina_a_cabeca_e_a_retomada_da_o_mesmo_resultado(tmp_path):
    x, y, s = dados_pequenos()
    kw = dict(seed=2, log=lambda *_: None, rosto_inicio=N_ATRIBUTOS, p_moddrop=0.5, sinalizadores=s, lambda_max=0.3,
              epocas_lambda=4)
    inteiro = treinar_gru(x, y, x, y, 3, epocas=4, **kw)
    assert inteiro.adversario is not None and inteiro.config["n_sinalizadores"] == 4
    treinar_gru(x, y, x, y, 3, epocas=2, checkpoint=tmp_path, **kw)
    retomado = treinar_gru(x, y, x, y, 3, epocas=4, checkpoint=tmp_path, retomar=True, **kw)
    assert all(torch.equal(inteiro.state_dict()[k], retomado.state_dict()[k]) for k in inteiro.state_dict())


def test_inicial_copia_so_a_gru_do_pretreino():
    x, y, _ = dados_pequenos()
    pre = ClassificadorGRU(1000, n_atributos=178, n_sinalizadores=7)
    with torch.no_grad():
        for p in pre.gru.parameters():
            p.fill_(0.01)
    estado = pre.state_dict()
    m = treinar_gru(x, y, x, y, 3, seed=0, epocas=0, log=lambda *_: None, inicial=estado)
    assert all(torch.equal(m.gru.state_dict()[k], pre.gru.state_dict()[k]) for k in m.gru.state_dict())
    assert m.saida[1].out_features == 3


def test_pesos_com_cabeca_adversarial_carregam(tmp_path):
    from treino.modelos import salvar_pesos

    m = ClassificadorGRU(3, n_atributos=178, n_sinalizadores=5)
    salvar_pesos(m, tmp_path, {"x": 1})
    m2, meta = carregar_pesos(tmp_path)
    assert meta["arquitetura"]["n_sinalizadores"] == 5 and m2.adversario.out_features == 5


# --- Slovo -----------------------------------------------------------------------------------------------

TSV = (
    "attachment_id\ttext\tuser_id\theight\twidth\tlength\ttrain\tbegin\tend\n"
    "aaa-1\tА\tu1\t640\t360\t100.0\tTrue\t10\t50\n"
    "aaa-2\tБ\tu1\t640\t360\t100.0\tFalse\t10\t50\n"
    "noaaa-1\tno_event\tu1\t640\t360\t10.0\tTrue\t0\t10\n"
    "bbb-1\tА\tu2\t640\t360\t100.0\tTrue\t10\t50\n"
)


def test_slovo_le_as_anotacoes_e_monta_o_membro_e_a_amostra():
    linhas = slovo.parse_anotacoes(TSV)
    assert len(linhas) == 4 and len(slovo.sinais(linhas)) == 3
    assert slovo.membro(linhas[0]) == "train/aaa-1.mp4" and slovo.membro(linhas[1]) == "test/aaa-2.mp4"
    a = slovo.amostra(linhas[0])
    assert (a.origem, a.sinal, a.sinalizador, a.detalhe) == ("slovo", "А", "slovo-u1", "aaa-1")


@pytest.mark.parametrize("aid", ["../x", "a/b", "a b", ""])
def test_slovo_recusa_identificador_fora_do_padrao(aid):
    with pytest.raises(ValueError):
        slovo.parse_anotacoes(TSV.replace("aaa-1\tА", f"{aid}\tА", 1))


def test_validacao_do_slovo_e_por_pessoa_e_fixa():
    linhas = [slovo.Linha(f"v{i}", "А", f"u{i % 40:02d}", True) for i in range(800)]
    v1, v2 = slovo.validacao_por_pessoa(linhas), slovo.validacao_por_pessoa(linhas)
    assert v1 == v2 and v1
    n_val = sum(slovo.sinalizador(x.user_id) in v1 for x in linhas)
    assert 0.12 < n_val / 800 < 0.2
    assert slovo.piloto(linhas, 10) == slovo.piloto(list(reversed(linhas)), 10)  # não depende da ordem


# --- Critério --------------------------------------------------------------------------------------------


def resumo(**kw):
    base = {"acuracia": 0.836, "f1": 0.823, "outra_base": 0.188, "pior_pessoa": 0.70, "diferenca_tv": 0.11,
            "vazamento_inteira": 0.40, "vazamento_so_rosto": float("nan")}
    return {**base, **kw}


def test_criterio_passa_so_com_todos_os_itens():
    ref = resumo()
    ok = resumo(acuracia=0.84, f1=0.83, outra_base=0.18, pior_pessoa=0.69, diferenca_tv=0.13, vazamento_so_rosto=0.49)
    assert all(p for _, p in rosto_v2.avaliar(ref, ok))
    for ruim in (dict(acuracia=0.835), dict(f1=0.82), dict(outra_base=0.19), dict(pior_pessoa=0.67),
                 dict(diferenca_tv=0.15), dict(vazamento_so_rosto=0.51)):
        assert not all(p for _, p in rosto_v2.avaliar(ref, {**ok, **ruim})), ruim


def test_criterio_exige_o_piso_de_81_4():
    ref = resumo(acuracia=0.80, f1=0.7, outra_base=0.3)
    r = resumo(acuracia=0.81, f1=0.8, outra_base=0.2, pior_pessoa=0.7, diferenca_tv=0.1, vazamento_so_rosto=0.3)
    assert not rosto_v2.avaliar(ref, r)[0][1]


# --- Execução de ponta a ponta (sintética) ---------------------------------------------------------------


def conjunto(pessoas, n_por, f, rng):
    c = Conjunto(n_atributos=f)
    for p in pessoas:
        for i in range(n_por):
            y = ["A", "B", NENHUM][i % 3]
            x = rng.normal(size=(N_QUADROS, f)).astype(np.float32) * 0.1
            x[:, 0] += {"A": 1, "B": -1, NENHUM: 0}[y]
            c.add(x, y, p, p.split("-")[0], video=f"{p}-{i}")
    return c


def test_executar_grava_so_metricas_e_pesos_sem_classificador_de_pessoa(tmp_path):
    rng = np.random.default_rng(0)
    f = N_ATRIBUTOS + N_ATRIBUTOS_ROSTO_V2
    conjs = {
        "treino": conjunto(["minds-01", "minds-03", "ifce-01", "ifce-03", "minds-04"], 12, f, rng),
        "validacao": conjunto(list(rosto_v2.VALIDACAO_V3), 6, f, rng),
        "teste": conjunto(["minds-02", "minds-07", "ifce-02", "ifce-04"], 6, f, rng),
        "externo": Conjunto(n_atributos=f),
        "webcam_sinais": Conjunto(n_atributos=f),
    }
    d = rosto_v2.Dados(conjs, ["A", "B", NENHUM], {"x.npz": "0" * 64}, {"treino": [], "validacao": [], "teste": []}, True)
    m = rosto_v2.executar(d, rosto_v2.VARIANTES[3], 0, tmp_path / "s0", lambda_max=0.3, log=lambda *_: None)
    gravados = {p.name for p in (tmp_path / "s0").iterdir()}
    assert gravados == {"checkpoint", "metricas.json", "modelo.safetensors", "modelo.json", "modelo.sha256"}
    meta = json.loads((tmp_path / "s0" / "modelo.json").read_text(encoding="utf-8"))
    assert meta["p_moddrop"] == 0.5 and meta["lambda_max"] == 0.3 and meta["versao_rosto"] == 2
    assert set(m["por_pessoa"]) == set(rosto_v2.VALIDACAO_V3) | {"minds-02", "minds-07", "ifce-02", "ifce-04"}
    v = m["vazamento_representacao"]
    assert 0 <= v["entrada_inteira"] <= 1 and 0 <= v["so_rosto"] <= 1 and v["acaso"] == pytest.approx(1 / 5)
