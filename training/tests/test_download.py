import hashlib
import io
from pathlib import Path

import pytest

from treino import config
from treino.baixar import HashMismatch, Item, fetch, git_blob_check, md5_check, sha256_check
from treino.fontes import ifce_items, minds_items, read_list, safe_relative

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
