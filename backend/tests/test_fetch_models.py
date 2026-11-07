"""scripts/fetch_models.py, sem rede: downloads injetados (ver docs/architecture.md)."""

import hashlib
import unicodedata
from pathlib import Path

import pytest

from scripts import fetch_models as fm
from src.ml import registry


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


FILES = {"a.bin": b"conteudo-a", "sub/b.txt": b"conteudo-b"}
EXPECTED = {name: _sha(data) for name, data in FILES.items()}


def fake_fetcher(content: dict[str, bytes], calls: list | None = None):
    def fetch(names: list[str], staging: Path) -> dict[str, str]:
        if calls is not None:
            calls.append(list(names))
        for name in names:
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            (staging / name).write_bytes(content[name])
        return {}

    return fetch


def _write(dest: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        (dest / name).write_bytes(data)


# 1
def test_arquivo_integro_e_pulado_sem_download(tmp_path):
    dest = tmp_path / "modelo"
    _write(dest, FILES)
    calls: list = []
    report = fm.sync_files("x", dest, EXPECTED, fake_fetcher(FILES, calls))
    assert report.ok and report.skipped == 2 and calls == []


# 2
def test_arquivo_corrompido_e_baixado_de_novo(tmp_path):
    dest = tmp_path / "modelo"
    _write(dest, {**FILES, "a.bin": b"corrompido"})
    calls: list = []
    report = fm.sync_files("x", dest, EXPECTED, fake_fetcher(FILES, calls))
    assert report.ok and report.downloaded == 1 and report.skipped == 1
    assert calls == [["a.bin"]]
    assert (dest / "a.bin").read_bytes() == FILES["a.bin"]
    assert not (tmp_path / ".modelo.staging").exists()


# 3
def test_download_com_hash_errado_falha_e_nao_vai_para_o_destino(tmp_path):
    dest = tmp_path / "modelo"
    report = fm.sync_files("x", dest, EXPECTED, fake_fetcher({**FILES, "a.bin": b"trocado"}))
    assert not report.ok
    assert ("a.bin", "SHA-256 diferente") in report.failures
    assert not (dest / "a.bin").exists()
    assert (dest / "sub/b.txt").read_bytes() == FILES["sub/b.txt"]


# 4
@pytest.mark.parametrize("name", ["../x", "a/../../x", "/abs", "C:x", "a\\b", "a//b", "nul\x00", ""])
def test_nome_malicioso_e_rejeitado(tmp_path, name):
    assert not fm.safe_relpath(name)
    report = fm.sync_files("x", tmp_path / "d", {name: "0" * 64}, fake_fetcher({}))
    assert report.failures == [(name, "nome inválido")]
    assert not (tmp_path.parent / "x").exists()


def test_nomes_validos_de_glosa_sao_aceitos():
    for name in ["EU", "ZANGADO(+)", "CLARO&OPERADORA", "1P_AJUDAR_2S", "Checkpoints/checkpoint_best.pt",
                 unicodedata.normalize("NFD", "VIOLÊNCIA")]:
        assert fm.safe_relpath(name), name


# 5
def test_ponteiro_diferente_do_manifesto_falha(tmp_path, monkeypatch):
    expected = {"EU": _sha(b"eu"), "GOSTAR": _sha(b"gostar")}
    monkeypatch.setattr(fm, "bundle_pointers", lambda: {"EU": (_sha(b"eu"), 2), "GOSTAR": (_sha(b"OUTRO"), 5)})
    downloaded: list = []

    async def fake_lfs(names, pointers, staging, concurrency):
        downloaded.extend(names)
        for name in names:
            (staging / name).write_bytes(name.lower().encode())
        return {}

    monkeypatch.setattr(fm, "_download_lfs", fake_lfs)
    report = fm.sync_files("b", tmp_path / "BR", expected, fm.make_bundle_fetcher(expected, 10_000))
    assert downloaded == ["EU"]
    assert ("GOSTAR", "ponteiro difere do manifesto versionado") in report.failures
    assert (tmp_path / "BR" / "EU").is_file() and not (tmp_path / "BR" / "GOSTAR").exists()


# 6
def test_passar_do_teto_aborta_o_artefato(tmp_path):
    big = {"a.bin": b"x" * 2000}
    report = fm.sync_files("x", tmp_path / "d", {"a.bin": _sha(big["a.bin"])}, fake_fetcher(big), max_bytes=1000)
    assert not report.ok and "teto" in report.failures[0][1]
    assert not (tmp_path / "d" / "a.bin").exists()


def test_bundles_acima_do_teto_nem_comecam(tmp_path, monkeypatch):
    expected = {"EU": _sha(b"eu")}
    monkeypatch.setattr(fm, "bundle_pointers", lambda: {"EU": (_sha(b"eu"), 5_000)})
    with pytest.raises(fm.FetchError, match="teto"):
        fm.make_bundle_fetcher(expected, 1_000)(["EU"], tmp_path)


# 7
def test_nfd_contado_listado_e_colisao_detectada(tmp_path):
    nfd = unicodedata.normalize("NFD", "VIOLÊNCIA_DOMÉSTICA")
    other_nfd = unicodedata.normalize("NFD", "CAFÉ")
    names = ["EU", nfd, other_nfd, "CAFÉ"]  # "CAFÉ" em NFC colide com o NFD
    out = tmp_path / "BR.nfd.txt"
    not_nfc, collisions = fm.nfd_report(names, out)
    assert sorted(not_nfc) == sorted([nfd, other_nfd])
    assert collisions == ["CAFÉ"]
    text = out.read_text(encoding="utf-8")
    assert f"{nfd}\tVIOLÊNCIA_DOMÉSTICA" in text


# 8
def test_seed_from_copia_so_o_que_bate(tmp_path):
    seed = tmp_path / "seed"
    _write(seed, {"a.bin": FILES["a.bin"], "sub/b.txt": b"versao-errada"})
    calls: list = []
    report = fm.sync_files("x", tmp_path / "d", EXPECTED, fake_fetcher(FILES, calls), seed_dir=seed)
    assert report.ok and report.seeded == 1 and report.downloaded == 1
    assert calls == [["sub/b.txt"]]


# 9
def test_tagger_adulterado_falha_e_orienta_uv_sync(tmp_path, monkeypatch):
    manifest = tmp_path / "tagger.sha256"
    manifest.write_text(f"{'0' * 64} *data/tagger.pkl\n", encoding="utf-8")
    monkeypatch.setattr(registry, "VLIBRAS_PACKAGE_MANIFEST", manifest)
    report = fm.run_tagger()
    assert not report.ok and "uv sync" in report.failures[0][1]


def test_tagger_instalado_confere():
    assert fm.run_tagger().ok


# 10
@pytest.fixture
def isolated_main(tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(fm, "LOG_FILE", tmp_path / "fetch.log")
    monkeypatch.setattr(fm, "require_git", lambda: None)
    monkeypatch.setattr(fm, "run_tagger", lambda: fm.Report("t", expected=1, skipped=1))
    monkeypatch.setattr(fm, "run_bundles", lambda seed: fm.Report("b", expected=1, skipped=1))
    return monkeypatch


def test_codigo_de_saida_zero_quando_tudo_integro(isolated_main):
    isolated_main.setattr(fm, "run_whisper", lambda seed: fm.Report("w", expected=4, skipped=4))
    assert fm.main(["--no-neural"]) == 0


def test_codigo_de_saida_diferente_de_zero_com_falha(isolated_main):
    isolated_main.setattr(fm, "run_whisper", lambda seed: fm.Report("w", expected=4, skipped=3,
                                                                     failures=[("model.bin", "SHA-256 diferente")]))
    assert fm.main(["--no-neural"]) == 1


def test_erro_inesperado_de_um_artefato_vira_falha_sem_derrubar_os_outros(isolated_main):
    def boom(seed):
        raise fm.FetchError("git clone falhou (código 128)")

    isolated_main.setattr(fm, "run_whisper", boom)
    assert fm.main(["--no-neural"]) == 1


def test_manifesto_dos_bundles_versionado_e_valido():
    expected = registry.safe_load.read_manifest(fm.BUNDLES_MANIFEST)
    assert len(expected) == 23_397
    assert all(fm.safe_relpath(name) and "/" not in name for name in expected)


def test_log_nao_tem_urls_de_download(isolated_main, tmp_path):
    import logging

    def noisy(seed):
        logging.getLogger("httpx").info('HTTP Request: GET https://x/objects/abc?token=SEGREDO "HTTP/1.1 200 OK"')
        return fm.Report("w", expected=4, skipped=4)

    isolated_main.setattr(fm, "run_whisper", noisy)
    fm.main(["--no-neural"])
    assert "SEGREDO" not in (tmp_path / "fetch.log").read_text(encoding="utf-8")
