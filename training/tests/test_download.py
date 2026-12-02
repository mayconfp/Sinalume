import hashlib
import io
import threading
from pathlib import Path

import pytest

from treino import baixar, config
from treino.baixar import HashMismatch, Item, fetch, git_blob_check, md5_check, sha256_check
from treino.fontes import (
    FONTES,
    ITENS,
    PERFIS,
    ifce_items,
    eqt_items,
    mendeley_items,
    minds_items,
    read_list,
    safe_relative,
    synae_items,
)

CONTEUDO = b"video falso " * 1000


class Resposta(io.BytesIO):
    def __init__(self, data: bytes, status: int):
        super().__init__(data)
        self.status = status


def opener_de(data: bytes, falhar_em: int | None = None):
    """Servidor falso com suporte a Range; `falhar_em` corta a primeira conexão nesse byte."""
    chamadas = []

    def abrir(url, start):
        chamadas.append(start)
        corpo = data[start:]
        if falhar_em is not None and len(chamadas) == 1:
            corpo = corpo[: falhar_em - start]

            class Cortada(Resposta):
                def read(self, n=-1):
                    bloco = super().read(n)
                    if not bloco:
                        raise ConnectionError("conexão caiu")
                    return bloco

            return Cortada(corpo, 206 if start else 200)
        return Resposta(corpo, 206 if start else 200)

    abrir.chamadas = chamadas
    return abrir


def item(tmp_path: Path, check) -> Item:
    return Item("https://exemplo/arquivo", tmp_path / "arquivo.zip", len(CONTEUDO), check)


def test_baixa_confere_md5_e_marca(tmp_path):
    it = item(tmp_path, md5_check(hashlib.md5(CONTEUDO).hexdigest()))
    assert fetch(it, opener=opener_de(CONTEUDO), log=lambda *_: None)
    assert it.dest.read_bytes() == CONTEUDO
    assert (tmp_path / "arquivo.zip.ok").exists()
    # Segunda vez: já conferido, não baixa de novo.
    assert not fetch(it, opener=opener_de(b"outra coisa"), log=lambda *_: None)


def test_retoma_de_onde_parou(tmp_path):
    abrir = opener_de(CONTEUDO, falhar_em=5000)
    it = item(tmp_path, sha256_check(hashlib.sha256(CONTEUDO).hexdigest()))
    assert fetch(it, opener=abrir, log=lambda *_: None, sleep=lambda _: None)
    assert it.dest.read_bytes() == CONTEUDO
    assert abrir.chamadas[0] == 0 and abrir.chamadas[1] == 5000  # pediu só o resto


def test_hash_errado_apaga_e_para(tmp_path):
    it = item(tmp_path, md5_check("0" * 32))
    with pytest.raises(HashMismatch):
        fetch(it, opener=opener_de(CONTEUDO), log=lambda *_: None)
    assert not it.dest.exists()
    assert not (tmp_path / "arquivo.zip.part").exists()
    assert not (tmp_path / "arquivo.zip.ok").exists()


def test_hash_de_blob_do_git():
    # `git hash-object` de "hello\n" é ce013625030ba8dba906f756967f9e9ca394464a
    def check_bytes(data, expected, tmp):
        p = tmp / "x"
        p.write_bytes(data)
        return git_blob_check(expected)(p)

    import tempfile

    with tempfile.TemporaryDirectory() as d:
        assert check_bytes(b"hello\n", "ce013625030ba8dba906f756967f9e9ca394464a", Path(d))
        assert not check_bytes(b"hello!\n", "ce013625030ba8dba906f756967f9e9ca394464a", Path(d))


def test_pasta_de_dados_dentro_do_repositorio_e_recusada(monkeypatch):
    monkeypatch.setenv(config.ENV_VAR, str(config.REPO_ROOT / "training" / "dados"))
    with pytest.raises(config.ConfigError, match="dentro do repositório"):
        config.data_dir()


def test_pasta_de_dados_obrigatoria(monkeypatch, tmp_path):
    monkeypatch.delenv(config.ENV_VAR, raising=False)
    with pytest.raises(config.ConfigError, match="defina"):
        config.data_dir(env_file=tmp_path / ".env-inexistente")


def test_pasta_de_dados_lida_do_env(monkeypatch, tmp_path):
    monkeypatch.delenv(config.ENV_VAR, raising=False)
    env = tmp_path / ".env"
    env.write_text(f"OUTRA=1\n{config.ENV_VAR}={tmp_path / 'dados'}\n", encoding="utf-8")
    assert config.data_dir(env_file=env) == (tmp_path / "dados").resolve()


@pytest.mark.parametrize("nome", ["../x.mp4", "/etc/passwd", "a/../../b", "C:/x.mp4", "a\\..\\b", ""])
def test_caminho_inseguro_e_rejeitado(nome):
    with pytest.raises(ValueError):
        safe_relative(nome)


def test_listas_de_checksum_versionadas(tmp_path):
    minds = read_list(config.CHECKSUMS / "minds-rgb.md5")
    ifce = read_list(config.CHECKSUMS / "ifce-videos.sha1")
    assert len(minds) == 12 and all(len(e.digest) == 32 for e in minds)
    assert len(ifce) == 260 and all(len(e.digest) == 40 for e in ifce)
    assert sum(e.size for e in minds) == 64_794_431_997
    # Só o RGB do registro 2667329; nada do RGB-D (4322983/4322984).
    assert all("2667329" in i.url for i in minds_items(tmp_path))
    assert all("/9275f10e13d79540d2b9953411a173a93d6c361e/workspace/images/train/" in i.url for i in ifce_items(tmp_path))


def test_fontes_novas_com_licenca_registro_e_pasta_propria(tmp_path):
    eqt, synae, mendeley = eqt_items(tmp_path), synae_items(tmp_path), mendeley_items(tmp_path)
    assert [i.dest.name for i in eqt] == ["LICENSE.txt", "README.md", "Libras-EQT-UECE (RGB).zip"]
    assert all("/records/21398895/files/" in i.url for i in eqt)  # só a 4ª versão (CC BY-NC 4.0)
    assert not any("-T.zip" in i.url or "Landmarks" in i.url for i in eqt)
    assert len(synae) == 256 and sum(i.size for i in synae) == 562_635_801
    assert len({i.dest.parent.name for i in synae}) == 10  # uma pasta por registro (trilha)
    assert all(i.url.startswith("https://zenodo.org/records/") for i in synae)
    assert len(mendeley) == 1 and mendeley[0].size == 31_292_736
    # cada fonte na sua pasta, sempre dentro da pasta de dados
    pastas = {
        "eqt": {i.dest.relative_to(tmp_path).parts[0] for i in eqt},
        "synae": {i.dest.relative_to(tmp_path).parts[0] for i in synae},
        "mendeley": {i.dest.relative_to(tmp_path).parts[0] for i in mendeley},
    }
    assert pastas == {"eqt": {"eqt-uece"}, "synae": {"synae"}, "mendeley": {"mendeley"}}
    assert all(i.url.startswith("https://") for itens in (eqt, synae, mendeley) for i in itens)


def test_toda_fonte_baixavel_tem_licenca_conferida():
    assert set(ITENS) <= set(FONTES)
    assert {f.licenca for f in FONTES.values()} <= {"CC-BY-4.0", "CC-BY-SA-4.0", "CC-BY-NC-4.0", "LicenseRef-Slovo-Public-License"}
    assert [n for n, f in FONTES.items() if "NC" in f.licenca] == ["eqt"]  # só a EQT é não comercial
    assert FONTES["mendeley"].uso == "glosa"  # texto: nunca entra no treino de sinais
    assert all(f.uso == "sinais" for n, f in FONTES.items() if n not in ("mendeley", "slovo", "popsign"))
    # Slovo e PopSign: só pré-treino (docs/machine-learning.md, docs/machine-learning.md), nunca num perfil de treino
    for pre in ("slovo", "popsign"):
        assert FONTES[pre].uso == "pre-treino" and not any(pre in fs for fs in PERFIS.values())
    assert all(f.registro.startswith("https://") for f in FONTES.values())
    assert "libras10" not in FONTES  # só Kinect, sem vídeo RGB: fora das fontes


def test_nome_do_synae_fora_do_padrao_e_recusado(tmp_path, monkeypatch):
    lista = tmp_path / "synae.md5"
    lista.write_text("0" * 32 + "  10  sem-registro.mp4" + chr(10), encoding="utf-8")
    monkeypatch.setattr("treino.fontes.CHECKSUMS", tmp_path)
    with pytest.raises(ValueError):
        synae_items(tmp_path)


def test_parcial_maior_que_o_publicado_recomeca(tmp_path):
    it = item(tmp_path, sha256_check(hashlib.sha256(CONTEUDO).hexdigest()))
    (tmp_path / "arquivo.zip.part").write_bytes(CONTEUDO + b"lixo de outro processo")
    abrir = opener_de(CONTEUDO)
    assert fetch(it, opener=abrir, log=lambda *_: None)
    assert it.dest.read_bytes() == CONTEUDO and abrir.chamadas == [0]


def test_dois_downloads_do_mesmo_arquivo_nao_rodam_juntos(tmp_path):
    from treino.baixar import DownloadEmAndamento, trava

    it = item(tmp_path, sha256_check(hashlib.sha256(CONTEUDO).hexdigest()))
    with trava(tmp_path / "arquivo.zip.lock"):
        with pytest.raises(DownloadEmAndamento):
            fetch(it, opener=opener_de(CONTEUDO), log=lambda *_: None)
    assert not (tmp_path / "arquivo.zip.part").exists()
    assert fetch(it, opener=opener_de(CONTEUDO), log=lambda *_: None)  # a trava foi solta


def test_perfis_separam_as_licencas():
    from treino.fontes import FONTES, PERFIS, licencas, nao_comercial

    assert all(FONTES[f].licenca == "CC-BY-4.0" for f in PERFIS["cc-by"])
    assert not nao_comercial("cc-by") and nao_comercial("gratuito")
    assert set(PERFIS["gratuito"]) == {"minds", "ifce", "eqt"}
    # Synae é só teste externo, e o Mendeley é texto: nenhum entra num perfil de treino.
    assert not {"synae", "mendeley"} & set(PERFIS["cc-by"] + PERFIS["gratuito"])
    assert {d["licenca"] for d in licencas("gratuito")} == {"CC-BY-4.0", "CC-BY-NC-4.0"}


GRANDE = bytes(range(256)) * 4096  # 1 MB


def servidor_de_trechos(data: bytes, cair_no_primeiro: bool = False, status: int = 206, sobra: int = 0):
    """Servidor falso que responde `bytes=a-b`; opcionalmente corta a primeira conexão de cada trecho."""
    chamadas: list[tuple[int, int]] = []
    trava_ = threading.Lock()

    def abrir(url, inicio, fim):
        with trava_:
            primeira = all(c[1] != fim for c in chamadas)
            chamadas.append((inicio, fim))
        corpo = data[inicio : fim + 1] + b"x" * sobra
        if cair_no_primeiro and primeira:
            corpo = corpo[: len(corpo) // 2]

            class Cortada(Resposta):
                def read(self, n=-1):
                    bloco = super().read(n)
                    if not bloco:
                        raise ConnectionError("conexão caiu")
                    return bloco

            return Cortada(corpo, status)
        return Resposta(corpo, status)

    abrir.chamadas = chamadas
    return abrir


def item_grande(tmp_path: Path) -> Item:
    return Item("https://exemplo/grande.tar", tmp_path / "grande.tar", len(GRANDE),
                sha256_check(hashlib.sha256(GRANDE).hexdigest()))


@pytest.fixture
def partes_pequenas(monkeypatch):
    monkeypatch.setattr(baixar, "PARTES_MIN_BYTES", 1024)


def test_em_partes_monta_o_arquivo_e_confere(tmp_path, partes_pequenas):
    abrir = servidor_de_trechos(GRANDE)
    it = item_grande(tmp_path)
    assert baixar.fetch_partes(it, 4, abrir=abrir, log=lambda *_: None)
    assert it.dest.read_bytes() == GRANDE
    assert len(abrir.chamadas) == 4
    assert not list(tmp_path.glob("*.part*"))
    assert not baixar.fetch_partes(it, 4, abrir=abrir, log=lambda *_: None)  # já conferido


def test_nunca_mais_que_quatro_conexoes(tmp_path, partes_pequenas):
    abrir = servidor_de_trechos(GRANDE)
    assert baixar.fetch_partes(item_grande(tmp_path), 50, abrir=abrir, log=lambda *_: None)
    assert len(abrir.chamadas) == baixar.CONEXOES_MAX == 4


def test_em_partes_retoma_cada_trecho(tmp_path, partes_pequenas):
    abrir = servidor_de_trechos(GRANDE, cair_no_primeiro=True)
    it = item_grande(tmp_path)
    assert baixar.fetch_partes(it, 4, abrir=abrir, log=lambda *_: None, sleep=lambda _: None)
    assert it.dest.read_bytes() == GRANDE
    assert len(abrir.chamadas) == 8  # cada trecho caiu uma vez e retomou do meio
    assert all(inicio > 0 for inicio, _ in abrir.chamadas[4:])


def test_em_partes_hash_errado_apaga_e_para(tmp_path, partes_pequenas):
    it = Item("https://exemplo/grande.tar", tmp_path / "grande.tar", len(GRANDE), sha256_check("0" * 64))
    with pytest.raises(HashMismatch):
        baixar.fetch_partes(it, 4, abrir=servidor_de_trechos(GRANDE), log=lambda *_: None)
    assert not list(tmp_path.glob("grande.tar.part*")) and not it.dest.exists()


@pytest.mark.parametrize("servidor", [{"status": 200}, {"sobra": 10}])
def test_servidor_que_ignora_o_trecho_para_o_download(tmp_path, partes_pequenas, servidor):
    with pytest.raises(baixar.RangeIgnorado):
        baixar.fetch_partes(item_grande(tmp_path), 4, abrir=servidor_de_trechos(GRANDE, **servidor),
                            log=lambda *_: None)
    assert not (tmp_path / "grande.tar").exists()


def test_arquivo_pequeno_vai_numa_conexao_so(tmp_path):
    abrir = servidor_de_trechos(CONTEUDO)
    it = item(tmp_path, md5_check(hashlib.md5(CONTEUDO, usedforsecurity=False).hexdigest()))
    assert baixar.fetch_partes(it, 4, abrir=abrir, log=lambda *_: None)
    assert it.dest.read_bytes() == CONTEUDO and abrir.chamadas == [(0, len(CONTEUDO) - 1)]


def test_trecho_so_por_https():
    with pytest.raises(ValueError, match="só HTTPS"):
        baixar._abrir_trecho("http://exemplo/x.tar", 0, 10)
