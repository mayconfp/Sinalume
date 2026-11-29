"""Normalização v3: mão pela geometria do corpo e mão em repouso (baixa e parada) como ausente."""

import numpy as np
import pytest

from treino.landmarks import MAO_DIR, MAO_ESQ, N_MAO, N_PONTOS, OMBRO_DIR, OMBRO_ESQ, POSE, PULSO_DIR, PULSO_ESQ
from treino.normalizar import (
    LIMITE_ALTURA,
    LIMITE_VELOCIDADE,
    N_ATRIBUTOS,
    VERSAO_NORMALIZACAO,
    SequenciaVazia,
    analisar,
    limpar,
    normalizar,
    presenca,
    trechos_sem_maos,
)
from treino.treinar import outra_base

W, H = 640, 480
# Imagem sem espelho: o lado esquerdo da pessoa aparece à direita (x maior).
PULSO_E, PULSO_D = (0.65, 0.6), (0.35, 0.6)
LARGURA_OMBROS = 0.2 * W / H  # em proporção da altura
PEITO, REPOUSO = 0.7, 0.5 + (LIMITE_ALTURA + 0.3) * LARGURA_OMBROS


def corpo(t: int = 10) -> np.ndarray:
    p = np.full((t, N_PONTOS, 3), np.nan, dtype=np.float32)
    p[:, POSE] = 0.0
    p[:, 0, :2] = (0.5, 0.3)
    p[:, OMBRO_ESQ, :2] = (0.6, 0.5)
    p[:, OMBRO_DIR, :2] = (0.4, 0.5)
    p[:, PULSO_ESQ, :2] = PULSO_E
    p[:, PULSO_DIR, :2] = PULSO_D
    return p


def mao(x: float, y: float) -> np.ndarray:
    """21 pontos com o pulso (ponto 0) em (x, y) e os dedos um pouco acima."""
    m = np.zeros((N_MAO, 3), dtype=np.float32)
    m[:, 0] = x + np.linspace(-0.01, 0.01, N_MAO)
    m[:, 1] = y - np.linspace(0, 0.05, N_MAO)
    m[0, :2] = (x, y)
    return m


def test_maos_trocadas_pelo_mediapipe_voltam_para_o_lado_certo():
    p = corpo()
    p[:, MAO_ESQ] = mao(*PULSO_D)  # marcada como esquerda, mas está no pulso direito
    p[:, MAO_DIR] = mao(*PULSO_E)
    q = limpar(p, W, H)
    assert np.allclose(q[:, MAO_ESQ.start, :2], PULSO_E) and np.allclose(q[:, MAO_DIR.start, :2], PULSO_D)


def test_mao_sozinha_do_lado_errado_muda_de_lado():
    p = corpo()
    p[:, MAO_DIR] = mao(0.62, PEITO)  # perto do pulso esquerdo
    q = limpar(p, W, H)
    pres = presenca(q)
    assert pres[:, 1].all() and not pres[:, 2].any()


def test_duas_maos_do_mesmo_lado_se_resolvem_pela_distancia():
    p = corpo()
    perto, longe = (0.64, 0.6), (0.55, 0.6)  # as duas mais perto do pulso esquerdo
    p[:, MAO_DIR] = mao(*perto)
    p[:, MAO_ESQ] = mao(*longe)
    q = limpar(p, W, H)
    assert np.allclose(q[:, MAO_ESQ.start, :2], perto) and np.allclose(q[:, MAO_DIR.start, :2], longe)


def test_mao_no_lado_certo_nao_muda():
    p = corpo()
    p[:, MAO_ESQ] = mao(*PULSO_E)
    p[:, MAO_DIR] = mao(*PULSO_D)
    assert np.array_equal(limpar(p, W, H), p, equal_nan=True)


def test_sem_pose_fica_a_marcacao_do_mediapipe():
    p = corpo()
    p[:, POSE] = np.nan
    p[:, MAO_ESQ] = mao(*PULSO_D)
    assert np.array_equal(limpar(p, W, H), p, equal_nan=True)


def test_mao_parada_embaixo_vira_ausente_e_a_do_peito_continua():
    p = corpo()
    p[:, MAO_ESQ] = mao(0.62, REPOUSO)
    p[:, MAO_DIR] = mao(0.38, PEITO)
    pres = presenca(limpar(p, W, H))
    assert not pres[:, 1].any() and pres[:, 2].all()
    x = normalizar(p, W, H)
    assert (x[:, N_ATRIBUTOS - 2] == 0).all() and (x[:, N_ATRIBUTOS - 1] == 1).all()
    assert (x[:, MAO_ESQ.start * 2 : MAO_ESQ.stop * 2] == 0).all()


def test_mao_parada_visivel_igual_a_mao_fora_do_quadro():
    visivel, fora = corpo(), corpo()
    for p in (visivel, fora):
        p[:, MAO_DIR] = mao(0.38, PEITO)
    visivel[:, MAO_ESQ] = mao(0.62, REPOUSO)
    assert np.allclose(normalizar(visivel, W, H), normalizar(fora, W, H))


def test_repouso_com_a_mao_visivel_vira_nenhum_sinal():
    p = corpo(60)
    p[:, MAO_ESQ] = mao(0.62, REPOUSO)  # parada embaixo o vídeo inteiro
    p[:20, MAO_DIR] = mao(0.38, REPOUSO)
    p[20:40, MAO_DIR] = mao(0.38, PEITO)
    p[40:, MAO_DIR] = mao(0.38, REPOUSO)
    assert [(t.start, t.stop) for t in trechos_sem_maos(p, W, H)] == [(0, 18), (42, 60)]


def test_sem_ombros_nao_ha_filtro_de_repouso():
    p = corpo()
    p[:, [OMBRO_ESQ, OMBRO_DIR]] = np.nan
    p[:, MAO_ESQ] = mao(0.62, 0.99)
    assert presenca(limpar(p, W, H))[:, 1].all()


def test_versao_da_normalizacao():
    assert VERSAO_NORMALIZACAO == 3


def ms(n: int, fps: float) -> np.ndarray:
    return (np.arange(n) * 1000 / fps).astype(np.int64)


def test_mao_baixa_em_movimento_continua():
    """O caso da ifce-06: sinal feito embaixo, com a mão se mexendo."""
    p = corpo(30)
    x = 0.62 + 0.03 * np.sin(np.arange(30) / 2)  # vai e volta, bem acima do limite de velocidade
    for i in range(30):
        p[i, MAO_ESQ] = mao(float(x[i]), REPOUSO)
    a = analisar(p, W, H, ms(30, 30))
    assert (a.vel[2:-2, 0] > LIMITE_VELOCIDADE).all()
    assert presenca(limpar(p, W, H, ms(30, 30)))[:, 1].all()


def test_quadro_perdido_nao_muda_o_repouso():
    p = corpo(20)
    p[:, MAO_ESQ] = mao(0.62, REPOUSO)
    p[10, MAO_ESQ] = np.nan
    a = analisar(p, W, H, ms(20, 30))
    assert a.repouso[np.arange(20) != 10, 0].all()


def test_salto_isolado_nao_decide_sozinho():
    p = corpo(20)
    p[:, MAO_ESQ] = mao(0.62, REPOUSO)
    p[10, MAO_ESQ] = mao(0.66, REPOUSO)  # um quadro só, longe dos outros
    a = analisar(p, W, H, ms(20, 30))
    assert a.repouso[:, 0].all()


def test_repouso_igual_a_30_e_a_15_quadros_por_segundo():
    rapido, lento = corpo(40), corpo(20)
    deriva = np.linspace(0, 0.01, 40)  # quase parada: bem abaixo do limite em larguras de ombro/s
    for i in range(40):
        rapido[i, MAO_ESQ] = mao(0.62 + float(deriva[i]), REPOUSO)
    lento[:, MAO_ESQ] = rapido[::2, MAO_ESQ]
    a30, a15 = analisar(rapido, W, H, ms(40, 30)), analisar(lento, W, H, ms(20, 15))
    assert np.allclose(a30.vel[::2, 0], a15.vel[:, 0], atol=0.05)
    assert a30.repouso[:, 0].all() and a15.repouso[:, 0].all()


def test_tempo_fora_de_ordem_e_recusado():
    with pytest.raises(SequenciaVazia):
        normalizar(corpo(5), W, H, np.array([0, 33, 33, 66, 99]))


def test_erros_em_sinais_da_outra_base():
    base_de = {0: "minds", 1: "minds", 2: "ifce"}
    y = np.array([0, 0, 0, 1, 3])
    pred = np.array([0, 1, 2, 2, 0])  # o 3 ("nenhum") fica de fora
    assert outra_base(y, pred, base_de) == "66.7%"
    assert outra_base(y[:1], pred[:1], base_de) == "-"
