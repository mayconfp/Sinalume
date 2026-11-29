"""Extrator v2 e v3: expressão facial guardada só como 52 blendshapes, e o uso deles no treino (--rosto)."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from tests.test_normalizar import H, W, corpo, mao
from treino import config, manifesto
from treino.aumento import aumentar
from treino.dados import N_ATRIBUTOS_ROSTO, carregar, ler_rosto
from treino.extrair import conferir_destinos, desempatar, destino, salvar, tarefas_synae
from treino.landmarks import BLENDSHAPES, MAO_DIR, N_BLENDSHAPES, VERSAO_EXTRATOR, Sequencia, blendshapes, extrair
from treino.normalizar import N_ATRIBUTOS, N_QUADROS, normalizar
from treino.rotulos import Amostra, amostra_synae
from treino.webcam import TEXTO_CONSENTIMENTO

# --- Extrator ----------------------------------------------------------------------------------------


def resultado_rosto(nomes=BLENDSHAPES, valor=0.5):
    """Resultado falso do FaceLandmarker, com a malha de 478 pontos que nunca pode ser guardada."""
    cats = [SimpleNamespace(category_name=n, score=valor) for n in nomes]
    malha = [SimpleNamespace(x=0.1, y=0.2, z=0.0)] * 478
    return SimpleNamespace(face_blendshapes=[cats], face_landmarks=[malha])


def test_versoes_do_extrator_e_da_pasta_andam_juntas():
    assert VERSAO_EXTRATOR == config.VERSAO_LANDMARKS == 4
    assert N_BLENDSHAPES == 52 and BLENDSHAPES[0] == "_neutral" and len(set(BLENDSHAPES)) == 52


def test_blendshapes_lidos_na_ordem_e_sem_rosto_viram_nan():
    assert np.allclose(blendshapes(resultado_rosto()), 0.5)
    assert np.isnan(blendshapes(SimpleNamespace(face_blendshapes=[], face_landmarks=[]))).all()


def test_modelo_com_outra_ordem_ou_outro_tamanho_para_a_extracao():
    trocado = list(BLENDSHAPES)
    trocado[1], trocado[2] = trocado[2], trocado[1]
    with pytest.raises(ValueError, match="blendshape 1"):
        blendshapes(resultado_rosto(trocado))
    with pytest.raises(ValueError, match="51"):
        blendshapes(resultado_rosto(BLENDSHAPES[:51]))


class ExtratorComRosto:
    def __init__(self, t):
        self.p = corpo(t)
        self.n = 0

    def quadro(self, rgb, ts):
        self.n += 1
        rosto = np.full(N_BLENDSHAPES, np.nan, np.float32) if self.n % 2 else np.full(N_BLENDSHAPES, 0.3, np.float32)
        return self.p[self.n - 1], rosto


def test_extrair_junta_o_rosto_por_quadro():
    quadros = [(np.zeros((4, 4, 3), np.uint8), i * 33) for i in range(6)]
    seq = extrair(quadros, ExtratorComRosto(6))
    assert seq.rosto.shape == (6, 52)
    assert np.isnan(seq.rosto[0]).all() and np.allclose(seq.rosto[1], 0.3)


def test_npz_v2_guarda_so_blendshapes_e_o_indicador(tmp_path):
    seq = Sequencia(corpo(4), np.arange(4) * 33, W, H, rosto=np.full((4, 52), 0.2, np.float32))
    seq.rosto[0] = np.nan
    dest = tmp_path / "x.npz"
    salvar(dest, seq, Amostra("minds", "AZUL", "minds-01", "rep1"), "v.mp4")
    with np.load(dest, allow_pickle=False) as z:
        assert set(z.files) == {"pontos", "tempo_ms", "largura", "altura", "rosto", "rosto_detectado", "meta"}
        assert z["rosto"].shape == (4, 52)
        assert list(z["rosto_detectado"]) == [False, True, True, True]
        meta = json.loads(str(z["meta"]))
    assert meta["versao_extrator"] == VERSAO_EXTRATOR and meta["blendshapes"] == list(BLENDSHAPES)
    assert "face_landmarker.task" in meta["modelos"]


def test_npz_sem_rosto_continua_como_no_v1(tmp_path):
    dest = tmp_path / "x.npz"
    salvar(dest, Sequencia(corpo(4), np.arange(4) * 33, W, H), Amostra("minds", "AZUL", "minds-01", "rep1"), "v")
    with np.load(dest, allow_pickle=False) as z:
        assert "rosto" not in z.files
    with pytest.raises(ValueError, match="extrator v2"):
        ler_rosto(dest)


# --- Pastas e manifestos por versão ------------------------------------------------------------------


def test_versoes_em_pastas_e_manifestos_separados(tmp_path):
    assert config.landmarks_dir(tmp_path, 1) == tmp_path / "landmarks"
    assert config.landmarks_dir(tmp_path, 2) == tmp_path / "landmarks-v2"
    assert config.landmarks_dir(tmp_path, 3) == tmp_path / "landmarks-v3"
    assert config.landmarks_dir(tmp_path) == tmp_path / "landmarks-v4"
    assert manifesto.caminho(tmp_path, 1).name == "landmarks.sha256"
    assert manifesto.caminho(tmp_path, 2).name == "landmarks-v2.sha256"
    assert manifesto.caminho(tmp_path, 3).name == "landmarks-v3.sha256"
    assert manifesto.caminho(tmp_path).name == "landmarks-v4.sha256"
    v1 = config.landmarks_dir(tmp_path, 1) / "minds" / "a.npz"
    v1.parent.mkdir(parents=True)
    v1.write_bytes(b"v1")
    manifesto.registrar(tmp_path, v1, versao=1)
    assert manifesto.ler(tmp_path, 1) and not manifesto.ler(tmp_path)  # a versão atual não enxerga o v1


# --- Normalização com rosto (fase 8) ------------------------------------------------------------------


def test_rosto_segue_o_mesmo_recorte_e_a_mesma_reamostragem():
    t = 40
    p = corpo(t)
    p[10:30, MAO_DIR] = mao(0.38, 0.7)  # mão só no meio: o recorte vai de 8 a 32
    extra = np.zeros((t, N_ATRIBUTOS_ROSTO))
    extra[:, 25] = np.arange(t)  # jawOpen cresce com o quadro
    extra[:, -1] = 1
    extra[0:5, :] = np.nan  # sem rosto no começo (fora do recorte)
    x = normalizar(p, W, H, extra=extra)
    assert x.shape == (N_QUADROS, N_ATRIBUTOS + N_ATRIBUTOS_ROSTO)
    assert np.allclose(x[:, :N_ATRIBUTOS], normalizar(p, W, H))  # mãos e corpo não mudam
    jaw = x[:, N_ATRIBUTOS + 25]
    assert jaw[0] == pytest.approx(8) and jaw[-1] == pytest.approx(31)


def test_rosto_ausente_vira_zero_e_tamanho_errado_e_recusado():
    p = corpo(10)
    p[:, MAO_DIR] = mao(0.38, 0.7)
    x = normalizar(p, W, H, extra=np.full((10, N_ATRIBUTOS_ROSTO), np.nan))
    assert (x[:, N_ATRIBUTOS:] == 0).all()
    from treino.normalizar import SequenciaVazia

    with pytest.raises(SequenciaVazia):
        normalizar(p, W, H, extra=np.zeros((9, N_ATRIBUTOS_ROSTO)))


def test_aumento_nao_mexe_no_rosto():
    x = np.zeros((1, N_QUADROS, N_ATRIBUTOS + N_ATRIBUTOS_ROSTO), np.float32)
    x[0, :, N_ATRIBUTOS:] = 0.7
    x[0, :, 98] = 1
    x[0, :, 100] = 1
    out = aumentar(x, [(False, True)], [], seed=0)  # só pode tirar a mão direita
    assert np.allclose(out[0, :, N_ATRIBUTOS:], 0.7)


def test_carregar_com_rosto(tmp_path):
    base = tmp_path / "dados"
    p = corpo(30)
    p[5:25, MAO_DIR] = mao(0.38, 0.7)
    seq = Sequencia(p, np.arange(30) * 33, W, H, rosto=np.full((30, 52), 0.4, np.float32))
    for pessoa in ("minds-01", "minds-02", "minds-07"):
        dest = config.landmarks_dir(base) / "minds" / pessoa / "AZUL_rep1.npz"
        salvar(dest, seq, Amostra("minds", "AZUL", pessoa, "rep1"), "v.mp4")
        manifesto.registrar(base, dest)
    divisao = {"treino": ["minds-01"], "validacao": ["minds-02"], "teste": ["minds-07"]}
    conjs = carregar(base, list(manifesto.ler(base)), divisao, rosto=True)
    x = conjs["treino"].matriz()
    assert x.shape[2] == N_ATRIBUTOS + N_ATRIBUTOS_ROSTO
    assert np.allclose(x[0, :, N_ATRIBUTOS : N_ATRIBUTOS + 52], 0.4) and np.allclose(x[0, :, -1], 1)
    assert carregar(base, list(manifesto.ler(base)), divisao)["treino"].matriz().shape[2] == N_ATRIBUTOS


# --- Synae e consentimento ---------------------------------------------------------------------------


def test_amostra_do_synae_guarda_o_rotulo_original():
    assert amostra_synae("20725165/Acalmar - Descansar.mp4") == Amostra("synae", "Acalmar - Descansar", "synae", "20725165")
    for ruim in ("sem-registro.mp4", "abc/x.mp4", "20725165/x.mov", "20725165/a/b.mp4"):
        with pytest.raises(ValueError):
            amostra_synae(ruim)


def test_nomes_que_so_diferem_no_acento_nao_se_sobrescrevem(tmp_path):
    nomes = ["20725227/Avó.mp4", "20725227/Avô.mp4", "20724677/C.mp4", "20724677/Ç.mp4", "20724677/D.mp4"]
    tarefas = [(tmp_path / n, amostra_synae(n), n) for n in nomes]
    with pytest.raises(ValueError, match="mesmo destino"):
        conferir_destinos(tarefas, tmp_path)
    ok = desempatar(tarefas, tmp_path)
    conferir_destinos(ok, tmp_path)
    destinos = [destino(tmp_path, a).name for _, a, _ in ok]
    assert len(set(destinos)) == 5
    assert destinos[4] == "D_20724677.npz"  # sem colisão, o nome não muda
    assert [a.sinal for _, a, _ in ok] == ["Avó", "Avô", "C", "Ç", "D"]  # o rótulo original fica
    # não depende da ordem da lista
    invertido = {destino(tmp_path, a).name for _, a, _ in desempatar(tarefas[::-1], tmp_path)}
    assert invertido == set(destinos)


def test_synae_so_com_video_conferido(tmp_path):
    with pytest.raises(RuntimeError, match="Synae"):
        tarefas_synae(tmp_path)


def test_consentimento_cita_a_expressao_facial_e_que_nao_guarda_o_rosto():
    texto = TEXTO_CONSENTIMENTO.lower()
    assert "expressão facial" in texto and "blendshapes" in texto
    assert "sem a malha do rosto e sem imagem do rosto" in texto
