"""Rosto v3, frente B (docs/machine-learning.md): fusão, portão, ramo estreito e a escolha pela LOSO."""

import numpy as np
import pytest
import torch

from treino import rosto_v3
from treino.modelos import ClassificadorGRU, carregar_pesos, salvar_pesos, treinar_gru
from treino.normalizar import N_ATRIBUTOS, N_ATRIBUTOS_ROSTO_V2, N_QUADROS
from treino.rotulos import NENHUM


def p(*linhas):
    return np.array(linhas, dtype=float)


def test_fusao_com_peso_zero_e_so_as_maos_e_com_peso_um_so_o_rosto():
    m, r = p([0.7, 0.2, 0.1], [0.1, 0.1, 0.8]), p([0.1, 0.8, 0.1], [0.3, 0.3, 0.4])
    assert np.allclose(rosto_v3.fundir(m, r, 0.0), m, atol=1e-6)
    assert np.allclose(rosto_v3.fundir(m, r, 1.0), r, atol=1e-6)
    f = rosto_v3.fundir(m, r, 0.3)
    assert np.allclose(f.sum(1), 1) and f[0].argmax() == 0


def test_portao_usa_o_rosto_so_quando_as_maos_estao_em_duvida():
    m, r = p([0.95, 0.05], [0.55, 0.45]), p([0.1, 0.9], [0.2, 0.8])
    out = rosto_v3.portao(m, r, 0.7)
    assert np.array_equal(out[0], m[0]) and np.array_equal(out[1], r[1])


def test_configuracoes_na_ordem_de_simplicidade():
    c = rosto_v3.configs()
    assert c[0] == "maos" and c[-1] == "estreito" and len(c) == 1 + 4 + 3 + 1
    pr = {"maos": p([0.6, 0.4]), "rosto": p([0.2, 0.8]), "estreito": p([0.5, 0.5])}
    assert np.array_equal(rosto_v3.probas("maos", pr), pr["maos"])
    assert np.array_equal(rosto_v3.probas("portao-0.7", pr), pr["rosto"])


def test_validacao_interna_tem_uma_pessoa_de_cada_base_e_nunca_a_de_fora():
    pessoas = ["ifce-01", "ifce-03", "ifce-05", "minds-01", "minds-03", "minds-04"]
    for fora in pessoas:
        v = rosto_v3.validacao_interna(pessoas, fora)
        assert fora not in v and len(v) == 2
        assert {x.split("-")[0] for x in v} == {"minds", "ifce"}
    assert rosto_v3.validacao_interna(pessoas, "minds-04") == ["minds-01", "ifce-01"]


def test_ramo_estreito_tem_codificador_proprio_e_ruido_so_no_treino(tmp_path):
    f = N_ATRIBUTOS + N_ATRIBUTOS_ROSTO_V2
    m = ClassificadorGRU(3, n_atributos=f, rosto_estreito=8, ruido_rosto=0.5)
    assert m.codificador_rosto.in_features == N_ATRIBUTOS_ROSTO_V2 and m.gru.input_size == N_ATRIBUTOS + 8
    x = torch.randn(4, N_QUADROS, f)
    m.eval()
    assert torch.equal(m(x), m(x))  # sem ruído na previsão
    m.train()
    torch.manual_seed(0)
    a = m.representacao(x)
    torch.manual_seed(1)
    assert not torch.equal(a, m.representacao(x))  # com ruído no treino
    salvar_pesos(m, tmp_path, {})
    m2, meta = carregar_pesos(tmp_path)
    assert meta["arquitetura"]["rosto_estreito"] == 8 and m2.codificador_rosto.out_features == 8


def test_sem_ramo_estreito_o_modelo_e_o_de_antes():
    m = ClassificadorGRU(3, n_atributos=178)
    assert m.codificador_rosto is None and m.gru.input_size == 178
    assert not any(k.startswith("codificador_rosto") for k in m.state_dict())


def test_treino_com_ramo_estreito_roda():
    rng = np.random.default_rng(0)
    f = N_ATRIBUTOS + N_ATRIBUTOS_ROSTO_V2
    y = np.arange(30) % 3
    x = (rng.normal(size=(30, N_QUADROS, f)) * 0.1).astype(np.float32)
    x[:, :, 0] += y[:, None]
    m = treinar_gru(x, y, x, y, 3, epocas=3, log=lambda *_: None, rosto_inicio=N_ATRIBUTOS, p_moddrop=0.7,
                    sinalizadores=np.arange(30) % 4, lambda_max=0.3, rosto_estreito=8, ruido_rosto=0.1)
    assert m.config["rosto_estreito"] == 8 and m.adversario is not None


def test_escolha_pela_loso_desempata_pela_mais_simples(tmp_path):
    classes = ["A", "B", NENHUM]
    y = np.array([0, 1, 0, 1, 2])
    certo = np.eye(3)[y] * 0.9 + 0.033
    errado = np.eye(3)[[1, 0, 1, 0, 2]] * 0.9 + 0.033
    for pessoa in ("minds-01", "ifce-01"):
        pasta = tmp_path / "rosto-v3" / "loso" / pessoa
        pasta.mkdir(parents=True)
        for tipo, pr in (("maos", certo), ("rosto", errado), ("estreito", certo)):
            np.savez(pasta / f"{tipo}.npz", va=pr, fora=pr, y_va=y, y_fora=y, val=np.array(["x"]))
    out = rosto_v3.escolher(tmp_path, classes, log=lambda *_: None)
    assert out["escolhida"] == "maos"  # estreito empata com as mãos: fica a mais simples
    assert out["medias"]["maos"] == pytest.approx(1.0) and out["medias"]["portao-0.9"] == pytest.approx(1.0)


def test_manifesto_conferido_so_nas_fontes_do_treino(tmp_path):
    from treino import config, manifesto

    root = config.landmarks_dir(tmp_path)
    for rel in ("minds/a.npz", "slovo/b.npz"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(rel.encode())
    manifesto.registrar(tmp_path, root / "minds/a.npz")
    (root / "slovo/c.npz").write_bytes(b"em extracao")  # ainda sem registro
    assert set(manifesto.conferir(tmp_path, origens=("minds", "synae"))) == {"minds/a.npz"}
    with pytest.raises(manifesto.ManifestoInvalido, match="fora do manifesto"):
        manifesto.conferir(tmp_path)  # sem origens, confere tudo
    (root / "minds/x.npz").write_bytes(b"intruso")
    with pytest.raises(manifesto.ManifestoInvalido, match="minds/x.npz"):
        manifesto.conferir(tmp_path, origens=("minds",))
