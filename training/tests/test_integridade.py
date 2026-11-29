"""Fase 6: conferência dos vídeos, decodificando até o fim, sem apagar nem alterar nada."""

import zipfile

import numpy as np
import pytest

from treino.integridade import conferir, resumo, videos_zip


def video(path, quadros=6, w=32, h=24):
    import av

    with av.open(str(path), "w") as out:
        s = out.add_stream("mpeg4", rate=30)
        s.width, s.height, s.pix_fmt = w, h, "yuv420p"
        for i in range(quadros):
            img = np.full((h, w, 3), i * 30, np.uint8)
            for pkt in s.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                out.mux(pkt)
        for pkt in s.encode():
            out.mux(pkt)
    return path


def test_video_bom_e_conferido_ate_o_fim(tmp_path):
    v = conferir("a.mp4", lambda: video(tmp_path / "a.mp4").open("rb"))
    assert v.ok and v.quadros == 6 and (v.largura, v.altura) == (32, 24) and v.fps == pytest.approx(30, abs=1)


def test_video_quebrado_vira_falha_e_nao_e_apagado(tmp_path):
    ruim = tmp_path / "ruim.mp4"
    ruim.write_bytes(video(tmp_path / "b.mp4").read_bytes()[:200])
    v = conferir("ruim.mp4", lambda: ruim.open("rb"))
    assert not v.ok and v.erro
    assert ruim.exists()
    r = resumo([v, conferir("a.mp4", lambda: video(tmp_path / "a.mp4").open("rb"))])
    assert r["videos"] == 2 and r["ok"] == 1 and r["falhas"][0]["nome"] == "ruim.mp4"


def test_videos_do_zip_lidos_sem_extrair_e_com_nomes_validados(tmp_path):
    z = tmp_path / "x.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(video(tmp_path / "a.mp4"), "01_GLOSA/informante 1/a.mp4")
        zf.writestr("__MACOSX/01_GLOSA/._a.mp4", b"lixo")
        zf.writestr("leia.txt", b"texto")
    itens = list(videos_zip(z))
    assert [n for n, _ in itens] == ["01_GLOSA/informante 1/a.mp4"]
    assert conferir(*itens[0]).ok
    assert not (tmp_path / "01_GLOSA").exists()
    with zipfile.ZipFile(z, "a") as zf:
        zf.writestr("../fora.mp4", b"x")
    with pytest.raises(ValueError):
        list(videos_zip(z))
