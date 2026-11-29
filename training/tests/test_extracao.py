import json
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest

from tests.conftest import ExtratorFalso, landmark, resultado_mao
from treino.config import landmarks_dir
from treino import extrair as ex_mod
from treino import manifesto
from treino.landmarks import MAO_DIR, MAO_ESQ, N_PONTOS, POSE, extrair, montar_quadro, preparar_quadro
from treino.rotulos import amostra_ifce, amostra_minds, e_video_minds

# --- Rótulos -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("caminho", "sinal", "pessoa", "detalhe"),
    [
        ("Camarão/Joao_Camarao_R2.mp4", "CAMARÃO", "ifce-05", "R2"),
        ("Camarão/Ruiva_CamaraoR3.mp4", "CAMARÃO", "ifce-07", "R3"),  # sem "_" antes do ângulo
        ("Melão/Neurinia_Melao_R1.mp4", "MELÃO", "ifce-06", "R1"),  # grafia alternativa da pessoa
        ("Bom-dia/Carl_Bom_Dia_R1.mp4", "BOM-DIA", "ifce-02", "R1"),
    ],
)
def test_rotulos_do_ifce_normalizados(caminho, sinal, pessoa, detalhe):
    a = amostra_ifce(caminho)
    assert (a.sinal, a.sinalizador, a.detalhe, a.origem) == (sinal, pessoa, detalhe, "ifce")


@pytest.mark.parametrize(
    "caminho",
    ["Azul/Joao_Amor_R1.mp4", "Peixe/Joao_Peixe_R1.mp4", "Azul/Fulano_Azul_R1.mp4", "Azul/Joao_Azul_R4.mp4"],
)
def test_rotulo_do_ifce_inconsistente_para(caminho):
    with pytest.raises(ValueError):
        amostra_ifce(caminho)


def test_todos_os_videos_do_ifce_tem_rotulo_unico():
    from treino.config import CHECKSUMS
    from treino.fontes import read_list

    amostras = [amostra_ifce(e.name) for e in read_list(CHECKSUMS / "ifce-videos.sha1")]
    assert len(set(amostras)) == len(amostras) == 260
    assert len({a.sinal for a in amostras}) == 10
    assert len({a.sinalizador for a in amostras}) == 9


def test_rotulos_do_minds():
    a = amostra_minds("Sinalizador07/Canon/15MacaSinalizador07-6.mp4")
    assert (a.sinal, a.sinalizador, a.detalhe) == ("MAÇÃ", "minds-07", "rep6")
    for ruim in (
        "Sinalizador07/Canon/15BalaSinalizador07-1.mp4",  # número e nome não concordam
        "Sinalizador07/Canon/01AcontecerSinalizador08-1.mp4",  # pasta e arquivo de pessoas diferentes
        "Sinalizador13/Canon/01AcontecerSinalizador13-1.mp4",
    ):
        with pytest.raises(ValueError):
            amostra_minds(ruim)
    assert not e_video_minds("__MACOSX/Sinalizador07/Canon/._01AcontecerSinalizador07-1.mp4")
    assert not e_video_minds("Sinalizador07/.DS_Store")


# --- MediaPipe → quadro ------------------------------------------------------------------------------


def test_montar_quadro_por_lado_e_partes_ausentes():
    (h1, lm1), (h2, lm2) = resultado_mao("Left", 0.9, 0.1), resultado_mao("Right", 0.8, 0.9)
    hands = SimpleNamespace(handedness=[[h1], [h2]], hand_landmarks=[lm1, lm2])
    pose = SimpleNamespace(pose_landmarks=[[landmark(0.5, 0.5)] * 33])
    q = montar_quadro(hands, pose)
    assert q.shape == (N_PONTOS, 3)
    assert np.allclose(q[MAO_ESQ, 0], 0.1) and np.allclose(q[MAO_DIR, 0], 0.9)
    vazio = montar_quadro(SimpleNamespace(handedness=[], hand_landmarks=[]), SimpleNamespace(pose_landmarks=[]))
    assert np.isnan(vazio).all()


def test_duas_maos_do_mesmo_lado_ocupam_os_dois_lugares():
    (h1, lm1), (h2, lm2) = resultado_mao("Left", 0.6, 0.2), resultado_mao("Left", 0.9, 0.7)
    q = montar_quadro(SimpleNamespace(handedness=[[h1], [h2]], hand_landmarks=[lm1, lm2]), SimpleNamespace(pose_landmarks=[]))
    assert np.allclose(q[MAO_ESQ, 0], 0.7)  # a de maior confiança fica com o lado dela
    assert np.allclose(q[MAO_DIR, 0], 0.2)
    assert np.isnan(q[POSE]).all()


def test_tempo_estritamente_crescente():
    rgb = np.zeros((4, 4, 3), np.uint8)
    seq = extrair([(rgb, 0), (rgb, 0), (rgb, 5), (rgb, 3)], ExtratorFalso())
    assert list(seq.tempo_ms) == [0, 1, 5, 6]


def test_quadro_girado_conforme_o_video():
    class Frame:
        width, height, rotation = 64, 36, -90

        def reformat(self, width, height, format):
            assert format == "rgb24"
            return SimpleNamespace(to_ndarray=lambda: np.zeros((height, width, 3), np.uint8))

    img = preparar_quadro(Frame())
    assert img.shape == (64, 36, 3)  # retrato depois da rotação


# --- Zip, npz e manifesto ----------------------------------------------------------------------------


def zip_com(path, entradas: dict[str, bytes]):
    with zipfile.ZipFile(path, "w") as zf:
        for nome, data in entradas.items():
            zf.writestr(nome, data)
    return path


@pytest.mark.parametrize("nome", ["../fora.mp4", "/abs.mp4", "a/../../fora.mp4"])
def test_zip_com_caminho_perigoso_e_rejeitado(tmp_path, nome):
    z = zip_com(tmp_path / "x.zip", {nome: b"x"})
    with pytest.raises(ValueError):
        ex_mod.extrair_zip_seguro(z, tmp_path / "tmp")
    assert not (tmp_path / "fora.mp4").exists()


def test_zip_extrai_so_videos_de_verdade(tmp_path):
    z = zip_com(
        tmp_path / "x.zip",
        {
            "Sinalizador01/Canon/01AcontecerSinalizador01-1.mp4": b"v",
            "__MACOSX/Sinalizador01/Canon/._01AcontecerSinalizador01-1.mp4": b"m",
            "Sinalizador01/.DS_Store": b"d",
        },
    )
    nomes = ex_mod.extrair_zip_seguro(z, tmp_path / "tmp")
    assert nomes == ["Sinalizador01/Canon/01AcontecerSinalizador01-1.mp4"]


VIDEO = "Sinalizador01/Canon/01AcontecerSinalizador01-1.mp4"


def test_zip_do_macos_com_posicoes_erradas_em_4gb_e_extraido(tmp_path, monkeypatch):
    """O zipfile soma 2^32 às posições de um zip do macOS acima de 4 GB; o extrator acha a certa."""
    z = zip_com(tmp_path / "x.zip", {"Sinalizador01/.DS_Store": b"d", VIDEO: b"video"})
    infolist = zipfile.ZipFile.infolist
    ja_deslocados: set[int] = set()  # ZipInfo tem __slots__: marca pelo id

    def deslocado(self):
        infos = infolist(self)
        for i in infos:
            if id(i) not in ja_deslocados:
                i.header_offset += ex_mod.ZIP32
                ja_deslocados.add(id(i))
        return infos

    monkeypatch.setattr(zipfile.ZipFile, "infolist", deslocado)
    nomes = ex_mod.extrair_zip_seguro(z, tmp_path / "tmp")
    assert nomes == [VIDEO]
    assert (tmp_path / "tmp" / "Sinalizador01" / "Canon" / "01AcontecerSinalizador01-1.mp4").read_bytes() == b"video"


def test_fim_de_cada_entrada_e_refeito_com_as_posicoes_corrigidas(tmp_path):
    """A checagem de sobreposição do zipfile usa o fim de cada entrada; ele tem de seguir as posições certas."""
    z = zip_com(tmp_path / "x.zip", {"a.mp4": b"1" * 50, "b.mp4": b"2" * 50, "c.mp4": b"3" * 50})
    with zipfile.ZipFile(z) as zf:
        reais = [i.header_offset for i in zf.filelist]
        for i in zf.filelist[:2]:  # as duas primeiras como num zip do macOS: posição + 2^32
            i.header_offset += ex_mod.ZIP32
        ex_mod.corrigir_offsets(zf, z.stat().st_size)
        assert [i.header_offset for i in zf.filelist] == reais
        assert [i._end_offset for i in zf.filelist] == [*reais[1:], zf.start_dir]
        assert [zf.read(i) for i in zf.filelist] == [b"1" * 50, b"2" * 50, b"3" * 50]


def test_posicao_sem_cabecalho_com_o_mesmo_nome_nao_e_aceita(tmp_path):
    """Só vale a posição com a assinatura e o mesmo nome: um cabeçalho de outra entrada é recusado."""
    z = zip_com(tmp_path / "x.zip", {"a.mp4": b"1", "b.mp4": b"2"})
    with zipfile.ZipFile(z) as zf:
        a, b = zf.infolist()
        b.header_offset = a.header_offset + ex_mod.ZIP32  # aponta (módulo 2^32) para o cabeçalho de "a"
        ex_mod.corrigir_offsets(zf, z.stat().st_size)
        assert b.header_offset == a.header_offset + ex_mod.ZIP32  # não corrigiu para a entrada errada
        with pytest.raises(zipfile.BadZipFile):
            zf.open(b)


def test_processar_salva_npz_no_formato_certo(base, monkeypatch):
    monkeypatch.setattr(ex_mod, "Extrator", ExtratorFalso)
    rgb = np.zeros((720, 404, 3), np.uint8)
    monkeypatch.setattr(ex_mod, "quadros_do_video", lambda _: ((rgb, i * 33) for i in range(40)))
    a = amostra_ifce("Azul/Joao_Azul_R1.mp4")
    dest = ex_mod._processar(base / "x.mp4", ex_mod.destino(base, a), a, "Azul/Joao_Azul_R1.mp4", {})
    assert dest == landmarks_dir(base) / "ifce" / "ifce-05" / "AZUL_R1.npz"
    with np.load(dest, allow_pickle=False) as z:
        assert z["pontos"].shape == (40, N_PONTOS, 3) and z["pontos"].dtype == np.float32
        assert (int(z["largura"]), int(z["altura"])) == (404, 720)
        meta = json.loads(str(z["meta"]))
    assert meta["sinal"] == "AZUL" and meta["sinalizador"] == "ifce-05"
    assert "Joao" not in json.dumps(meta["sinalizador"])


def test_minds_apaga_a_pasta_temporaria(base, monkeypatch):
    from treino.config import CHECKSUMS
    from treino.fontes import read_list

    primeiro = read_list(CHECKSUMS / "minds-rgb.md5")[0].name
    zips = base / "minds" / "zips"
    zips.mkdir(parents=True)
    zip_com(zips / primeiro, {"Sinalizador01/Canon/01AcontecerSinalizador01-1.mp4": b"v"})
    (zips / (primeiro + ".ok")).write_text("conferido")
    vistos = []

    def rodar_falso(tarefas, base_, processos, log):
        vistos.extend((v.exists(), a.sinal) for v, a, _ in tarefas)

    monkeypatch.setattr(ex_mod, "rodar", rodar_falso)
    ex_mod.extrair_minds(base, 1, amostra_minds, log=lambda *_: None)
    assert vistos == [(True, "ACONTECER")]  # o vídeo existia durante a extração
    assert not (base / "minds" / "tmp").exists()  # e a pasta temporária sumiu depois


def test_manifesto_detecta_alteracao_e_arquivo_extra(base):
    pasta = landmarks_dir(base) / "ifce" / "ifce-01"
    pasta.mkdir(parents=True)
    a = pasta / "AZUL_R1.npz"
    a.write_bytes(b"dados")
    manifesto.registrar(base, a)
    assert manifesto.conferir(base) == {"ifce/ifce-01/AZUL_R1.npz": manifesto.sha256(a)}

    a.write_bytes(b"dadoz")  # um byte alterado
    with pytest.raises(manifesto.ManifestoInvalido, match="SHA-256 diferente"):
        manifesto.conferir(base)
    a.write_bytes(b"dados")
    (pasta / "intruso.npz").write_bytes(b"x")
    with pytest.raises(manifesto.ManifestoInvalido, match="fora do manifesto"):
        manifesto.conferir(base)


def test_manifesto_vazio_impede_o_treino(base):
    with pytest.raises(manifesto.ManifestoInvalido):
        manifesto.conferir(base)
