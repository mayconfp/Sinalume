"""PopSign ASL v1.0: listagem, nomes, extração segura do .tar e registro do hash no primeiro download."""

import io
import tarfile
import threading

import numpy as np
import pytest

from treino import baixar, popsign
from treino.fontes import FONTES
from treino.landmarks import MAO_DIR, N_PONTOS, NARIZ, OMBRO_DIR, OMBRO_ESQ, PULSO_DIR, PULSO_ESQ
from treino.popsign import Pacote

P = Pacote("game", "train", "TV")
OK = "TV/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-0.mp4"


def test_listagem_so_aceita_links_de_tar_com_nome_valido():
    html = (
        '<a href="../">..</a><a href="TV.tar/">TV.tar</a><a href="after.tar/">x</a>'
        '<a href="../../etc.tar/">x</a><a href="a b.tar/">x</a><a href="javascript:x.tar/">x</a>'
    )
    assert popsign.sinais_da_listagem(html) == ["TV", "after"]


def test_amostra_pelo_nome_do_video():
    a = popsign.amostra(OK, P)
    assert (a.origem, a.sinal, a.sinalizador) == ("popsign", "TV", "popsign-gtsignstudy4a-8039")
    assert a.detalhe == "game-train-2023_01_24_14_35_08_358-0"


def test_amostra_com_sufixo_done():
    a = popsign.amostra("TV/4a.7005-TV-2022_12_19_18_02_53.458-0-done.mp4", P)
    assert a.sinalizador == "popsign-4a-7005"
    assert a.detalhe == "game-train-2022_12_19_18_02_53_458-0-done"


@pytest.mark.parametrize(
    "membro",
    [
        "../TV/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-0.mp4",  # path traversal
        "/TV/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-0.mp4",  # raiz
        "after/gtsignstudy4a.8039-after-2023_01_24_14_35_08.358-0.mp4",  # outra pasta
        "TV/gtsignstudy4a.8039-after-2023_01_24_14_35_08.358-0.mp4",  # outro sinal no nome
        "TV/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-0.mov",  # outra extensão
        "TV/gtsignstudy4a.80x9-TV-2023_01_24_14_35_08.358-0.mp4",  # pessoa não numérica
        "TV/sub/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-0.mp4",  # subpasta
        "TV/gtsignstudy4a.8039-TV-; rm -rf.mp4",  # lixo no lugar da data
        "TV/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-0-done-done.mp4",  # sufixo repetido
        "TV/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-0-feito.mp4",  # outro sufixo
        "TV/gtsignstudy4a.8039-TV-2023_01_24_14_35_08.358-done.mp4",  # sufixo sem o número
    ],
)
def test_nome_fora_do_formato_e_recusado(membro):
    with pytest.raises(ValueError):
        popsign.amostra(membro, P)


def tar_com(*entradas) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        d = tarfile.TarInfo("TV")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        for nome, dados, tipo in entradas:
            info = tarfile.TarInfo(nome)
            info.type = tipo
            if tipo == tarfile.SYMTYPE:
                info.linkname = "../../segredo"
                tf.addfile(info)
            else:
                info.size = len(dados)
                tf.addfile(info, io.BytesIO(dados))
    return buf.getvalue()


def test_extrai_com_nome_gerado_aqui(tmp_path):
    tar = tmp_path / "a.tar"
    tar.write_bytes(tar_com((OK, b"video", tarfile.REGTYPE)))
    out, truncado = popsign.extrair_videos(tar, tmp_path / "v", P)
    assert not truncado
    assert [p.name for p, _, _ in out] == ["video_00000.mp4"]
    assert out[0][0].read_bytes() == b"video"
    assert out[0][2] == f"popsign_v1_0/game/train/TV.tar/{OK}"


@pytest.mark.parametrize(
    "entrada",
    [
        (OK, b"", tarfile.SYMTYPE),  # link simbólico
        ("TV/../../fora.mp4", b"x", tarfile.REGTYPE),  # path traversal
        ("TV/outra", b"", tarfile.DIRTYPE),  # pasta inesperada
    ],
)
def test_tar_malicioso_para_a_extracao(tmp_path, entrada):
    tar = tmp_path / "a.tar"
    tar.write_bytes(tar_com(entrada))
    with pytest.raises(ValueError):
        popsign.extrair_videos(tar, tmp_path / "v", P)
    assert not (tmp_path / "fora.mp4").exists() and not (tmp_path.parent / "fora.mp4").exists()


def _dois_videos(tmp_path):
    """Um .tar com dois vídeos de 2 KB cada (blocos de 512 bytes: dá para cortar no meio de um)."""
    dados = tar_com((OK, b"a" * 2048, tarfile.REGTYPE), (OK.replace("-0.mp4", "-1.mp4"), b"b" * 2048, tarfile.REGTYPE))
    return dados


@pytest.mark.parametrize(
    "corte, inteiros",
    [
        (512 * 1 + 512 + 2048 + 512 + 1024, 1),  # no meio do 2º vídeo
        (512 * 1 + 512 + 2048 + 100, 1),  # no meio do cabeçalho do 2º
        (512 * 1 + 512 + 1024, 0),  # no meio do 1º vídeo
    ],
)
def test_tar_cortado_no_servidor_aproveita_so_os_videos_inteiros(tmp_path, corte, inteiros):
    tar = tmp_path / "a.tar"
    tar.write_bytes(_dois_videos(tmp_path)[:corte])
    out, truncado = popsign.extrair_videos(tar, tmp_path / "v", P)
    assert truncado
    assert len(out) == inteiros
    for caminho, _, _ in out:
        assert caminho.read_bytes() == b"a" * 2048
    # o vídeo cortado não fica no disco
    assert sorted(f.name for f in (tmp_path / "v").glob("*")) == [c.name for c, _, _ in out]


def test_tar_inteiro_nao_e_marcado_como_truncado(tmp_path):
    tar = tmp_path / "a.tar"
    tar.write_bytes(_dois_videos(tmp_path))
    out, truncado = popsign.extrair_videos(tar, tmp_path / "v", P)
    assert not truncado and len(out) == 2


def test_pacote_truncado_fica_registrado_na_marca(tmp_path, monkeypatch):
    import treino.extrair

    monkeypatch.setattr(treino.extrair, "rodar", lambda tarefas, base, processos, log: len(tarefas))
    prep = popsign.Preparado(P, [(tmp_path / "x.mp4", None, "f")] * 38, 1.0, tmp_path / "tmp", truncado=True)
    linhas = []
    popsign.extrair_preparado(tmp_path, prep, 1, log=linhas.append)
    assert popsign.feito(tmp_path, P).read_text(encoding="utf-8") == "truncado no servidor: 38 vídeos inteiros\n"
    assert "TRUNCADO NO SERVIDOR" in linhas[0]


def test_video_grande_demais_e_recusado(tmp_path, monkeypatch):
    monkeypatch.setattr(popsign, "VIDEO_MAX_BYTES", 3)
    tar = tmp_path / "a.tar"
    tar.write_bytes(tar_com((OK, b"video", tarfile.REGTYPE)))
    with pytest.raises(ValueError, match="grande demais"):
        popsign.extrair_videos(tar, tmp_path / "v", P)


def test_hash_registrado_no_primeiro_download_e_conferido_depois(tmp_path):
    lista = tmp_path / "pacotes.sha256"
    popsign.registrar_hash(lista, P, "a" * 64)
    popsign.registrar_hash(lista, P, "a" * 64)  # o mesmo: aceita
    assert lista.read_text(encoding="utf-8") == f"{'a' * 64}  game-train-TV\n"
    with pytest.raises(baixar.HashMismatch):
        popsign.registrar_hash(lista, P, "b" * 64)


def test_pacotes_so_os_publicados_e_piloto_fixo():
    listas = {(c, d): ["TV", "after"] for c in popsign.CATEGORIAS for d in popsign.DIVISOES}
    listas[("non-game", "test")] = ["after"]
    ps = popsign.pacotes(["TV"], listas)
    assert len(ps) == 5 and Pacote("non-game", "test", "TV") not in ps
    with pytest.raises(ValueError):
        popsign.pacotes(["../x"], listas)
    todos = [f"s{i}" for i in range(250)]
    assert popsign.piloto(todos) == popsign.piloto(list(reversed(todos)))
    assert len(popsign.piloto(todos)) == popsign.N_PILOTO


def test_so_abre_o_servidor_do_popsign():
    with pytest.raises(ValueError, match="fora do PopSign"):
        popsign._abrir("https://example.com/x.tar")
    with pytest.raises(ValueError, match="fora do PopSign"):
        popsign._abrir("http://signdata.cc.gatech.edu/data/popsign_v1_0/x.tar")


def test_fonte_registrada_como_pre_treino_cc_by():
    f = FONTES["popsign"]
    assert f.licenca == "CC-BY-4.0" and f.uso == "pre-treino"


def test_piloto2_sem_os_sinais_do_piloto1_e_fixo():
    todos = [f"s{i}" for i in range(250)]
    p2 = popsign.piloto2(todos)
    assert len(p2) == popsign.N_PILOTO and not set(p2) & set(popsign.piloto(todos))
    assert p2 == popsign.piloto2(list(reversed(todos)))


class Relogio:
    def __init__(self):
        self.t = 0.0
        self.dormiu: list[float] = []

    def __call__(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.dormiu.append(s)
        self.t += s


def test_pausa_so_depois_do_tempo_de_trabalho():
    r = Relogio()
    pausa = popsign.Pausa(a_cada_s=100, duracao_s=20, relogio=r, dormir=r.dormir)
    assert not pausa.talvez(log=lambda m: None)  # começa a contar
    r.t = 99
    assert not pausa.talvez(log=lambda m: None)
    r.t = 100
    assert pausa.talvez(log=lambda m: None) and r.dormiu == [20]
    r.t += 50
    assert not pausa.talvez(log=lambda m: None)  # conta de novo depois da pausa


def test_baixa_o_proximo_enquanto_extrai_e_pula_os_feitos(tmp_path):
    lista = [Pacote("game", d, "TV") for d in popsign.DIVISOES]
    eventos: list[str] = []
    extraindo = threading.Event()
    soltar = threading.Event()

    def preparar_fn(base, p):
        eventos.append(f"baixa {p.divisao}")
        if p.divisao == "val":  # o segundo pacote é baixado durante a extração do primeiro
            assert extraindo.wait(5)
            soltar.set()
            return None  # já feito: pulado
        return popsign.Preparado(p, [], 0.0, tmp_path / p.nome)

    def extrair_fn(base, prep, processos, log):
        eventos.append(f"extrai {prep.pacote.divisao}")
        if prep.pacote.divisao == "train":
            extraindo.set()
            assert soltar.wait(5)
        return 3

    r = Relogio()
    pausa = popsign.Pausa(relogio=r, dormir=r.dormir)
    n = popsign.rodar_pacotes(tmp_path, lista, 1, log=lambda m: None, pausa=pausa,
                              preparar_fn=preparar_fn, extrair_fn=extrair_fn)
    assert n == 6
    assert eventos.index("baixa val") < eventos.index("extrai test")
    assert "extrai val" not in eventos and r.dormiu == []


def test_erro_no_download_para_a_rodada(tmp_path):
    def preparar_fn(base, p):
        raise baixar.HashMismatch("hash diferente")

    with pytest.raises(baixar.HashMismatch):
        popsign.rodar_pacotes(tmp_path, [P], 1, log=lambda m: None,
                              preparar_fn=preparar_fn, extrair_fn=lambda *a: 0)


def _pontos(t: int, mao_y: float | None) -> np.ndarray:
    """Sequência com ombros, nariz, pulsos e uma mão direita levantada (ou nenhuma)."""
    p = np.full((t, N_PONTOS, 3), np.nan, dtype=np.float32)
    p[:, NARIZ] = (0.5, 0.2, 0)
    p[:, OMBRO_ESQ] = (0.6, 0.4, 0)
    p[:, OMBRO_DIR] = (0.4, 0.4, 0)
    p[:, 3] = (0.62, 0.55, 0)
    p[:, 4] = (0.38, 0.55, 0)
    p[:, PULSO_ESQ] = (0.62, 0.7, 0)
    if mao_y is not None:
        p[:, PULSO_DIR] = (0.38, mao_y, 0)
        xs = np.linspace(0.33, 0.43, 21)
        p[:, MAO_DIR, 0] = xs + 0.005 * np.arange(t)[:, None]  # mexendo (não é repouso)
        p[:, MAO_DIR, 1] = mao_y
        p[:, MAO_DIR, 2] = 0
    return p


def test_regra_de_exclusao():
    t = np.arange(40) * 33.0
    assert popsign.motivo_exclusao(_pontos(40, 0.5), 540, 720, t) is None
    assert popsign.motivo_exclusao(_pontos(40, None), 540, 720, t) == "sem_mao"
    assert popsign.motivo_exclusao(_pontos(40, 0.99), 540, 720, t) == "cortado"
    curta = _pontos(40, None)
    curta[10:13] = _pontos(3, 0.5)  # mão em 3 quadros: janela de 3 + 2 margens = 7 < 8
    assert popsign.motivo_exclusao(curta, 540, 720, t) == "curta"


def test_deteccao_na_janela_e_criterio(tmp_path):
    t = np.arange(40) * 33.0
    arquivos = []
    for i, y in enumerate([0.5, 0.5, None]):
        f = tmp_path / f"v{i}.npz"
        np.savez(f, pontos=_pontos(40, y), tempo_ms=t, largura=np.int32(540), altura=np.int32(720),
                 rosto_detectado=np.ones(40, bool))
        arquivos.append(f)
    d = popsign.deteccao_janela(arquivos)
    assert d["videos"] == 3 and d["quadros"] == 80
    assert d["mao"] == 1.0 and d["rosto"] == 1.0 and d["ombros"] == 1.0
    assert d["sem_mao"] == pytest.approx(1 / 3) and d["curtas"] == 0
    assert not popsign.piloto2_passou(d)  # 33% sem mão > 1%
    assert popsign.piloto2_passou({**d, "sem_mao": 0.01})
    assert not popsign.piloto2_passou({**d, "sem_mao": 0.0, "mao": 0.79})
    assert not popsign.piloto2_passou({**d, "sem_mao": 0.0, "curtas": 0.03})


def test_criterio_do_piloto2_fixado_no_plano():
    assert (popsign.P2_MAO, popsign.P2_ROSTO, popsign.P2_OMBROS) == (0.80, 0.90, 0.90)
    assert (popsign.P2_CURTAS, popsign.P2_SEM_MAO) == (0.02, 0.01)
    assert (popsign.JANELA_MIN_QUADROS, popsign.BORDA_Y, popsign.BORDA_FRACAO) == (8, 0.97, 0.20)
    assert (popsign.PAUSA_A_CADA_S, popsign.PAUSA_S, popsign.PROCESSOS) == (4 * 3600, 20 * 60, 10)
