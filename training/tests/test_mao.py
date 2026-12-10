"""Normalização de uma mão para o alfabeto: invariâncias, proporção, espelho, aumento e entradas inválidas."""

import numpy as np
import pytest

from treino.mao import N_ATRIBUTOS_MAO, MaoInvalida, aumentar, espelhar, normalizar_mao


def mao(seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    p = rng.uniform(0.3, 0.7, (21, 3)).astype(np.float32)
    p[:, 2] = rng.uniform(-0.05, 0.05, 21)
    return p


def maior_distancia_xy(v: np.ndarray) -> np.ndarray:
    p = v.reshape(-1, 21, 3)
    return np.max(np.hypot(p[..., 0], p[..., 1]), axis=-1)


def test_formato_pulso_na_origem_e_escala_um():
    v = normalizar_mao(mao(), 1.0)
    assert v.shape == (N_ATRIBUTOS_MAO,) and v.dtype == np.float32
    assert np.allclose(v[:3], 0) and np.isclose(maior_distancia_xy(v), 1.0)


def test_nao_depende_da_posicao_nem_do_tamanho():
    p = mao()
    longe = p * 0.4 + np.array([0.2, -0.1, 0.0], np.float32)  # menor e em outro lugar da tela
    np.testing.assert_allclose(normalizar_mao(longe, 1.0), normalizar_mao(p, 1.0), atol=1e-5)


def test_proporcao_da_imagem():
    """A mesma mão numa imagem 2:1: o MediaPipe dá x (e z) em frações da largura, que é o dobro."""
    p = mao()
    larga = p.copy()
    larga[:, 0] = p[:, 0] / 2
    larga[:, 2] = p[:, 2] / 2
    np.testing.assert_allclose(normalizar_mao(larga, 2.0), normalizar_mao(p, 1.0), atol=1e-5)


def test_orientacao_conta():
    """Girar a mão muda o vetor: H e U só se distinguem pela orientação."""
    p = mao()
    girada = p.copy()
    girada[:, 0], girada[:, 1] = p[:, 1], -p[:, 0]
    assert not np.allclose(normalizar_mao(girada, 1.0), normalizar_mao(p, 1.0), atol=1e-3)


def test_espelho_e_a_mao_espelhada():
    p = mao()
    refletida = p.copy()
    refletida[:, 0] = 1 - p[:, 0]
    v = normalizar_mao(p, 1.0)
    np.testing.assert_allclose(espelhar(v), normalizar_mao(refletida, 1.0), atol=1e-5)
    np.testing.assert_array_equal(espelhar(espelhar(v)), v)
    assert espelhar(np.stack([v, v])).shape == (2, 63)


def test_aumento_mantem_a_normalizacao_e_e_reproduzivel():
    v = np.stack([normalizar_mao(mao(i), 1.0) for i in range(50)])
    a = aumentar(v, np.random.default_rng(1))
    b = aumentar(v, np.random.default_rng(1))
    np.testing.assert_array_equal(a, b)
    assert a.shape == v.shape and a.dtype == np.float32 and np.isfinite(a).all()
    assert np.allclose(a.reshape(-1, 21, 3)[:, 0], 0) and np.allclose(maior_distancia_xy(a), 1.0, atol=1e-5)
    assert not np.allclose(a, v)
    sem_nada = aumentar(v, np.random.default_rng(1), graus=0, esticar=0, ruido=0)
    espelhadas = ~np.isclose(sem_nada, v, atol=1e-5).all(axis=1)
    np.testing.assert_allclose(sem_nada[espelhadas], espelhar(v[espelhadas]), atol=1e-5)
    assert 10 < espelhadas.sum() < 40


@pytest.mark.parametrize(
    "pontos, proporcao",
    [
        (np.full((21, 3), np.nan), 1.0),
        (np.full((21, 3), np.inf), 1.0),
        (np.zeros((20, 3)), 1.0),
        (np.zeros((21, 2)), 1.0),
        (np.zeros((21, 3)), 1.0),  # todos no mesmo lugar: sem escala
        (None, float("nan")),
        (None, 0.0),
        (None, -1.0),
        (None, 1e9),
    ],
)
def test_entradas_invalidas(pontos, proporcao):
    with pytest.raises(MaoInvalida):
        normalizar_mao(mao() if pontos is None else pontos, proporcao)
