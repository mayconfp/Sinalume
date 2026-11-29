"""Aumento de dados com a mão parada (treino v3) e a validação deixando uma pessoa de fora."""

import numpy as np

from tests.test_normalizar import PEITO, H, W, corpo, mao, ms
from treino import treinar
from treino.aumento import (
    ALTURA_MAX,
    ALTURA_MIN,
    PRESENCA,
    TREMOR_P95,
    Molde,
    aumentar,
    com_aumento,
    maos_paradas,
    moldes_do_video,
)
from treino.dados import Conjunto
from treino.landmarks import MAO_DIR, MAO_ESQ, N_MAO, N_PONTOS
from treino.normalizar import LIMITE_ALTURA, N_ATRIBUTOS, N_QUADROS, analisar
from treino.rotulos import NENHUM

ESQ, DIR = PRESENCA + 1, PRESENCA + 2
FORMA = np.tile(np.linspace(0, 0.3, N_MAO)[:, None], (1, 2)).astype(np.float32)
FORMA[0] = 0


def exemplo(esquerda_ausente=range(N_QUADROS)) -> np.ndarray:
    """Sequência normalizada com a mão direita sinalizando e a esquerda ausente nos quadros dados."""
    x = np.zeros((N_QUADROS, N_ATRIBUTOS), dtype=np.float32)
    xy = x[:, :PRESENCA].reshape(N_QUADROS, N_PONTOS, 2)
    xy[:, MAO_DIR] = np.linspace(-0.5, 0.5, N_QUADROS)[:, None, None]
    x[:, PRESENCA] = 1
    x[:, DIR] = 1
    presente = np.ones(N_QUADROS, bool)
    presente[list(esquerda_ausente)] = False
    xy[presente, MAO_ESQ] = 0.4
    x[presente, ESQ] = 1
    return x


def mao_esq(x: np.ndarray) -> np.ndarray:
    return x[:, :PRESENCA].reshape(N_QUADROS, N_PONTOS, 2)[:, MAO_ESQ]


def test_copia_ganha_a_mao_parada_so_onde_ela_faltava():
    ausentes = range(10, 32)
    x = exemplo(ausentes)[None]
    molde = Molde(0, (0.8, 1.5), FORMA)
    out = aumentar(x, [(False, False)], [molde], seed=1)[0]  # tirar não se aplica: só pode acrescentar
    assert (out[:, ESQ] == 1).all()
    assert np.array_equal(out[:10], x[0, :10])  # os quadros com a mão de verdade não mudam
    pulso = mao_esq(out)[10:, 0]
    assert (pulso[:, 0] > 0).all()  # lado esquerdo da pessoa (x positivo)
    altura = np.median(pulso[:, 1])
    assert ALTURA_MIN - 2 * TREMOR_P95 <= altura <= ALTURA_MAX + 2 * TREMOR_P95
    forma = mao_esq(out)[10:] - mao_esq(out)[10:, :1]
    assert np.allclose(forma, FORMA, atol=1e-5)  # a mão inteira treme junto
    assert np.std(pulso, axis=0).max() < 2 * TREMOR_P95


def test_sem_molde_do_lado_usa_o_espelho_do_outro():
    x = exemplo()[None]
    out = aumentar(x, [(False, False)], [Molde(1, (-0.8, 1.5), FORMA)], seed=0)[0]
    assert (mao_esq(out)[:, 0, 0] > 0).all()


def test_copia_perde_a_mao_parada_e_nunca_mexe_na_entrada():
    x = exemplo(range(0))[None]  # mão esquerda presente o clipe inteiro
    antes = x.copy()
    out = aumentar(x, [(True, False)], [], seed=0)[0]  # sem moldes: só pode tirar
    assert (out[:, ESQ] == 0).all() and (mao_esq(out) == 0).all()
    assert (out[:, DIR] == 1).all()
    assert np.array_equal(x, antes)


def test_sem_caso_que_se_aplique_a_copia_fica_igual():
    x = exemplo(range(0))[None]
    x[0, :, DIR] = 1
    assert np.array_equal(aumentar(x, [(False, False)], [], seed=0), x)


def test_mesma_semente_mesmo_resultado():
    x = np.stack([exemplo(range(5, 20)), exemplo(range(0)), exemplo()])
    paradas = [(False, False), (True, False), (False, False)]
    moldes = [Molde(0, (0.8, 1.5), FORMA)]
    assert np.array_equal(aumentar(x, paradas, moldes, seed=3), aumentar(x, paradas, moldes, seed=3))
    xa, ya = com_aumento(x, np.array([0, 1, 2]), paradas, moldes, seed=3)
    assert len(xa) == 6 and list(ya) == [0, 1, 2, 0, 1, 2]
    assert np.array_equal(xa[:3], x)


def test_mao_parada_baixa_conta_como_parada_e_a_de_apoio_nao():
    baixa = 0.5 + (LIMITE_ALTURA - 0.2) * 0.2 * W / H  # abaixo de 1,0, mas acima do filtro de repouso
    p = corpo(30)
    p[:, MAO_ESQ] = mao(0.62, baixa)
    p[:, MAO_DIR] = mao(0.38, PEITO)
    assert maos_paradas(analisar(p, W, H, ms(30, 30))) == (True, False)
    p[:, MAO_ESQ] = mao(0.62, PEITO)  # mão de apoio parada na altura do peito
    assert maos_paradas(analisar(p, W, H, ms(30, 30))) == (False, False)


def test_molde_vem_da_mao_que_o_filtro_tirou():
    from tests.test_normalizar import REPOUSO

    p = corpo(30)
    p[:, MAO_ESQ] = mao(0.62, REPOUSO)
    moldes = moldes_do_video(analisar(p, W, H, ms(30, 30)))
    assert [m.lado for m in moldes] == [0]
    assert moldes[0].pulso[1] > LIMITE_ALTURA and moldes[0].forma.shape == (N_MAO, 2)
    assert np.allclose(moldes[0].forma[0], 0)


def test_validacao_por_pessoa_usa_moldes_so_do_treino_da_rodada(monkeypatch):
    rng = np.random.default_rng(0)
    marca = {"ifce-01": 1.0, "minds-01": 2.0, "minds-02": 3.0}  # cada pessoa com um molde reconhecível
    todos = Conjunto()
    for s, origem in (("minds-01", "minds"), ("minds-02", "minds"), ("ifce-01", "ifce")):
        for sinal in ("A", "B", NENHUM):
            for _ in range(3):
                x = rng.normal(size=(N_QUADROS, N_ATRIBUTOS)).astype(np.float32)
                forma = np.full((N_MAO, 2), marca[s], dtype=np.float32)
                todos.add(x, sinal, s, origem, (False, False), [Molde(0, (0.8, 1.5), forma)])
    vistos = []

    def espiao(x, y, paradas, moldes, seed=0):
        vistos.append({float(m.forma[0, 0]) for m in moldes})
        return x, y

    monkeypatch.setattr(treinar, "com_aumento", espiao)
    r = treinar.validacao_por_pessoa(todos, ["A", "B", NENHUM], seed=0, log=lambda *_: None)
    for fora, formas in zip(sorted(marca), vistos, strict=True):
        assert formas == {v for s, v in marca.items() if s != fora}
    assert len(r.so_sinais) == len(r.com_nenhum) == 3
    texto = treinar.texto_por_pessoa(r)
    assert "Só sinais: média" in texto and 'Com "nenhum sinal": média' in texto
