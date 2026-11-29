"""Extratores v3 e v4: rosto pelo recorte da cabeça; no v4, também os 3 ângulos da cabeça, e a passada
só do rosto sobre os pontos do v3."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from tests.test_normalizar import corpo
from treino import extrair as ex_mod
from treino import manifesto
from treino.landmarks import (
    ANGULOS_CABECA,
    N_ANGULOS,
    N_BLENDSHAPES,
    NARIZ,
    OMBRO_DIR,
    OMBRO_ESQ,
    RECORTE_ROSTO,
    ExtratorRosto,
    Sequencia,
    angulos,
    cabeca,
    recorte_cabeca,
    rosto_sobre_pontos,
)
from treino.rotulos import Amostra

H, W = 100, 200


def imagem():
    """Cada pixel guarda a própria posição (linha, coluna), para conferir de onde o recorte saiu."""
    img = np.zeros((H, W, 3), np.uint8)
    img[..., 0] = np.arange(H)[:, None]
    img[..., 1] = np.arange(W)[None, :] % 256
    img[..., 2] = 255
    return img


def pose(nariz=(0.5, 0.4), ombros_x=(0.4, 0.6), ombros_y=0.6):
    p = np.full((49, 3), np.nan, np.float32)
    p[NARIZ, :2] = nariz
    p[OMBRO_ESQ, :2] = (ombros_x[0], ombros_y)
    p[OMBRO_DIR, :2] = (ombros_x[1], ombros_y)
    return p


def test_recorte_centrado_no_nariz_com_lado_proporcional_aos_ombros():
    r = recorte_cabeca(imagem(), pose())
    lado = round(RECORTE_ROSTO * 0.2 * W)  # ombros a 40 px
    assert r.shape == (lado, lado, 3) and r.dtype == np.uint8
    c = lado // 2
    assert (r[c, c, 0], r[c, c, 1]) == (40, 100)  # o centro do recorte é o nariz (linha 40, coluna 100)


def test_recorte_que_sai_do_quadro_e_preenchido_com_preto():
    r = recorte_cabeca(imagem(), pose(nariz=(0.5, 0.05)))
    assert (r[0] == 0).all()  # acima do quadro
    assert (r[-1, :, 2] == 255).all()  # embaixo ainda é imagem


@pytest.mark.parametrize(
    "p",
    [
        pose(nariz=(np.nan, np.nan)),  # sem pose
        pose(ombros_x=(0.5, 0.51)),  # recorte pequeno demais
        pose(nariz=(5.0, 5.0)),  # fora do quadro
    ],
)
def test_sem_recorte_possivel_fica_sem_rosto(p):
    assert recorte_cabeca(imagem(), p) is None


class FaceQueNaoPodeSerChamada:
    def detect(self, image):
        raise AssertionError("sem recorte, o modelo do rosto nem roda")


def test_sem_recorte_o_rosto_e_nan_sem_rodar_o_modelo():
    er = ExtratorRosto.__new__(ExtratorRosto)
    er._face = FaceQueNaoPodeSerChamada()
    b, c = er.rosto(imagem(), pose(nariz=(np.nan, np.nan)))
    assert b.shape == (N_BLENDSHAPES,) and np.isnan(b).all()
    assert c.shape == (N_ANGULOS,) and np.isnan(c).all()


# --- Ângulos da cabeça (extrator v4) -------------------------------------------------------------------


def rot(guinada=0.0, arfagem=0.0, rolagem=0.0):
    """R = Rz(rolagem)·Ry(guinada)·Rx(arfagem), ângulos em graus."""
    y, x, z = np.radians([guinada, arfagem, rolagem])
    rx = np.array([[1, 0, 0], [0, np.cos(x), -np.sin(x)], [0, np.sin(x), np.cos(x)]])
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rz = np.array([[np.cos(z), -np.sin(z), 0], [np.sin(z), np.cos(z), 0], [0, 0, 1]])
    return rz @ ry @ rx


@pytest.mark.parametrize("g,a,r", [(0, 0, 0), (30, 0, 0), (0, -20, 0), (0, 0, 15), (25, -10, 5), (-40, 35, -20)])
def test_angulos_recuperam_guinada_arfagem_e_rolagem(g, a, r):
    assert np.allclose(angulos(rot(g, a, r)), [g, a, r], atol=1e-4)


def test_angulos_ignoram_escala_uniforme_e_recusam_matriz_invalida():
    assert np.allclose(angulos(3.7 * rot(10, 20, 30)), [10, 20, 30], atol=1e-4)
    assert np.isnan(angulos(np.zeros((3, 3)))).all()
    assert np.isnan(angulos(np.full((3, 3), np.nan))).all()


def test_da_matriz_so_saem_os_3_angulos():
    m = np.eye(4)
    m[:3, :3] = rot(12, -8, 3)
    m[:3, 3] = (1.5, -2.0, -40.0)  # translação: nunca sai
    face = SimpleNamespace(face_blendshapes=[["x"]], facial_transformation_matrixes=[m])
    c = cabeca(face)
    assert c.shape == (3,) and c.dtype == np.float32 and np.allclose(c, [12, -8, 3], atol=1e-3)
    sem_rosto = SimpleNamespace(face_blendshapes=[], facial_transformation_matrixes=[])
    assert np.isnan(cabeca(sem_rosto)).all()


class RostoFalso:
    def __init__(self):
        self.recebidos = []

    def rosto(self, rgb, pontos):
        self.recebidos.append(pontos)
        return np.full(N_BLENDSHAPES, 0.25, np.float32), np.full(N_ANGULOS, 5.0, np.float32)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def quadros(n, passo=33, h=H, w=W):
    return [(np.zeros((h, w, 3), np.uint8), i * passo) for i in range(n)]


def test_passada_so_do_rosto_usa_os_pontos_ja_extraidos():
    p, t = corpo(5), np.arange(5) * 33
    falso = RostoFalso()
    r, c = rosto_sobre_pontos(quadros(5), p, t, W, H, falso)
    assert r.shape == (5, N_BLENDSHAPES) and np.allclose(r, 0.25)
    assert c.shape == (5, N_ANGULOS) and np.allclose(c, 5.0)
    assert all(np.array_equal(a, b, equal_nan=True) for a, b in zip(falso.recebidos, p, strict=True))


@pytest.mark.parametrize(
    ("qs", "motivo"),
    [
        (quadros(4), "quadros"),  # vídeo mais curto
        (quadros(6), "quadro 5"),  # vídeo mais longo
        (quadros(5, passo=40), "quadro 1"),  # outros tempos
        (quadros(5, h=50), "quadro 0"),  # outro tamanho
    ],
)
def test_video_que_nao_bate_com_os_pontos_para_a_passada(qs, motivo):
    with pytest.raises(ValueError, match=motivo):
        rosto_sobre_pontos(qs, corpo(5), np.arange(5) * 33, W, H, RostoFalso())


@pytest.fixture
def v2(tmp_path, monkeypatch):
    """Um .npz da versão anterior (v3) conferido, e o MediaPipe trocado por falsos."""
    monkeypatch.setattr(ex_mod, "ExtratorRosto", lambda path: RostoFalso())
    monkeypatch.setattr(ex_mod, "quadros_do_video", lambda video: quadros(5))
    path = tmp_path / "v3" / "a.npz"
    seq = Sequencia(corpo(5), np.arange(5) * 33, W, H, rosto=np.full((5, 52), np.nan, np.float32))
    ex_mod.salvar(path, seq, Amostra("minds", "AZUL", "minds-01", "rep1"), "Sinalizador01.zip/a.mp4")
    return path, manifesto.sha256(path)


def test_v4_copia_maos_pose_e_tempos_do_v3_e_refaz_so_o_rosto(tmp_path, v2):
    dest = tmp_path / "v4" / "a.npz"
    a = Amostra("minds", "AZUL", "minds-01", "rep1")
    ex_mod._processar(tmp_path / "a.mp4", dest, a, "Sinalizador01.zip/a.mp4", {"face_landmarker.task": "x"}, v2)
    with np.load(v2[0]) as z3, np.load(dest) as z4:
        assert np.array_equal(z3["pontos"], z4["pontos"], equal_nan=True)
        assert np.array_equal(z3["tempo_ms"], z4["tempo_ms"])
        assert np.allclose(z4["rosto"], 0.25) and z4["rosto_detectado"].all()
        assert z4["cabeca"].shape == (5, 3) and np.allclose(z4["cabeca"], 5.0)
        assert set(z4.files) == {"pontos", "tempo_ms", "largura", "altura", "rosto", "rosto_detectado", "cabeca", "meta"}
        meta = json.loads(str(z4["meta"]))
    assert meta["versao_extrator"] == 4
    assert meta["pontos_de"] == {"versao_extrator": 3, "sha256": v2[1]}
    assert meta["rosto"] == {"recorte_cabeca": RECORTE_ROSTO, "modo": "IMAGE"}
    assert meta["cabeca"] == {"angulos": list(ANGULOS_CABECA), "unidade": "graus"}


def test_v2_alterado_ou_de_outro_video_para_a_passada(tmp_path, v2):
    a = Amostra("minds", "AZUL", "minds-01", "rep1")
    paths = {"face_landmarker.task": "x"}
    with pytest.raises(ValueError, match="manifesto"):
        ex_mod._processar(tmp_path / "a.mp4", tmp_path / "b.npz", a, "Sinalizador01.zip/a.mp4", paths, (v2[0], "0" * 64))
    with pytest.raises(ValueError, match="outro vídeo"):
        ex_mod._processar(tmp_path / "a.mp4", tmp_path / "b.npz", a, "Sinalizador01.zip/x.mp4", paths, v2)
    assert not (tmp_path / "b.npz").exists()


def test_regra_do_rosto_no_security_md_bate_com_o_extrator():
    """docs/security.md ("Machine learning") e o extrator v4 dizem o mesmo: 52 blendshapes, 3 ângulos da
    cabeça e o indicador; a matriz e a translação não são guardadas."""
    from treino.config import REPO_ROOT

    doc = " ".join((REPO_ROOT / "docs" / "security.md").read_text(encoding="utf-8").split())
    assert "só os 52 blendshapes do MediaPipe, os 3 ângulos da pose da cabeça (guinada, arfagem e rolagem)" in doc
    assert "a matriz e a translação não são guardadas" in doc
    assert "Blendshapes e ângulos da cabeça nunca vão para logs nem para o LLM" in doc
    assert N_BLENDSHAPES == 52 and N_ANGULOS == 3 and ANGULOS_CABECA == ("guinada", "arfagem", "rolagem")


class QuadroComPreenchimento:
    """Imita o PyAV: o ndarray devolvido tem linhas com bytes de preenchimento (não contíguo)."""

    width, height, rotation = 360, 640, 0

    def reformat(self, width, height, format):
        self.w, self.h = width, height
        return self

    def to_ndarray(self):
        largo = np.zeros((self.h, self.w * 3 + 24), np.uint8)  # 1.104 bytes por linha, como no Slovo
        largo[:, : self.w * 3] = np.arange(self.w * 3, dtype=np.uint16)[None, :] % 251
        return largo[:, : self.w * 3].reshape(self.h, self.w, 3)


def test_quadro_entregue_ao_mediapipe_e_sempre_contiguo():
    from treino.landmarks import preparar_quadro

    q = QuadroComPreenchimento()
    assert not q.reformat(360, 640, "rgb24").to_ndarray().flags["C_CONTIGUOUS"]
    img = preparar_quadro(q)
    assert img.flags["C_CONTIGUOUS"] and img.shape == (640, 360, 3)
    assert img.strides == (360 * 3, 3, 1)
    assert np.array_equal(img[0, :, 0], (np.arange(360) * 3) % 251)  # o conteúdo não muda
