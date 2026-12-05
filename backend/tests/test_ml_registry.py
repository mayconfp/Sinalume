"""safe_load (trazido do spike) e registry de modelos."""

import builtins
import hashlib
import pickle
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from src.deps import ModelsDep
from src.main import create_app
from src.ml import registry, safe_load
from tests.conftest import make_settings

torch = pytest.importorskip("torch")

MARKER = "CODIGO_DO_PICKLE_EXECUTADO"
# Baixados por `uv run python -m scripts.fetch_models` (ver docs/architecture.md).
REAL_WHISPER = Path(__file__).resolve().parents[1] / "models" / "whisper-large-v3-turbo"
REAL_VLIBRAS = Path(__file__).resolve().parents[1] / "models" / "vlibras-v1.3.4"


class _Malicious:
    """Ao ser desempacotado sem proteção, chamaria print(MARKER)."""

    def __reduce__(self):
        return (print, (MARKER,))


class _Executed(Exception):
    pass


def _boom(*_args):
    raise _Executed()


def _write_model(directory: Path, files: dict[str, bytes]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    lines = []
    for name, content in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        lines.append(f"{hashlib.sha256(content).hexdigest()} *{name}")
    manifest = directory.parent / f"{directory.name}.sha256"
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


# --- safe_load ---------------------------------------------------------------


def test_checkpoint_malicioso_e_rejeitado_sem_executar(tmp_path, monkeypatch):
    path = tmp_path / "malicioso.pt"
    torch.save({"model": _Malicious()}, path)
    monkeypatch.setattr(builtins, "print", _boom)
    with pytest.raises(pickle.UnpicklingError):
        safe_load.torch_load_weights_only(path)


def test_checkpoint_fora_da_lista_e_rejeitado(tmp_path):
    model_dir = tmp_path / "modelo"
    manifest = _write_model(model_dir, {"Checkpoints/checkpoint_best.pt": b"x"})
    safe_load.install_strict_loader(model_dir, manifest)
    other = tmp_path / "outro.pt"
    torch.save({"model": {}}, other)
    with pytest.raises(safe_load.ChecksumError):
        safe_load.strict_load_checkpoint(other)


def test_checkpoint_registrado_com_checksum_alterado_e_rejeitado(tmp_path):
    model_dir = tmp_path / "modelo"
    manifest = _write_model(model_dir, {"Checkpoints/checkpoint_best.pt": b"original"})
    (model_dir / "Checkpoints" / "checkpoint_best.pt").write_bytes(b"trocado")
    safe_load.install_strict_loader(model_dir, manifest)
    with pytest.raises(safe_load.ChecksumError):
        safe_load.strict_load_checkpoint(model_dir / "Checkpoints" / "checkpoint_best.pt")


def test_checksum_alterado_e_rejeitado(tmp_path):
    model_dir = tmp_path / "modelo"
    model_dir.mkdir()
    (model_dir / "a.txt").write_text("original", encoding="utf-8")
    manifest = tmp_path / "sums"
    manifest.write_text(f"{'0' * 64} *a.txt\n", encoding="utf-8")
    with pytest.raises(safe_load.ChecksumError):
        safe_load.verify_checksums(model_dir, manifest)


def test_caminho_fora_da_pasta_e_rejeitado(tmp_path):
    model_dir = tmp_path / "modelo"
    model_dir.mkdir()
    manifest = tmp_path / "sums"
    manifest.write_text(f"{'0' * 64} *../fora.txt\n", encoding="utf-8")
    with pytest.raises(safe_load.ChecksumError):
        safe_load.verify_checksums(model_dir, manifest)


def test_manifesto_vazio_ou_invalido_e_rejeitado(tmp_path):
    manifest = tmp_path / "sums"
    for content in ["", "isto nao e um hash\n"]:
        manifest.write_text(content, encoding="utf-8")
        with pytest.raises(safe_load.ChecksumError):
            safe_load.verify_checksums(tmp_path, manifest)


def test_loader_do_pacote_e_substituido(tmp_path):
    model_dir = tmp_path / "modelo"
    manifest = _write_model(model_dir, {"Checkpoints/checkpoint_best.pt": b"x"})
    safe_load.install_strict_loader(model_dir, manifest)
    from vlibras_translator.pure_torch_lightconv import translator as lc

    cls = next(o for o in vars(lc).values() if isinstance(o, type) and "_load_checkpoint" in vars(o))
    assert cls._load_checkpoint is safe_load.strict_load_checkpoint


def test_tagger_do_pacote_bate_com_o_checksum():
    safe_load.verify_checksums(registry._vlibras_package_dir(), registry.VLIBRAS_PACKAGE_MANIFEST)


@pytest.mark.real_models
@pytest.mark.skipif(not REAL_VLIBRAS.is_dir(), reason="modelo neural real não baixado")
def test_checkpoint_real_carrega():
    safe_load.install_strict_loader(REAL_VLIBRAS, registry.VLIBRAS_MANIFEST)
    checkpoint = safe_load.strict_load_checkpoint(REAL_VLIBRAS / safe_load.NEURAL_CHECKPOINT)
    assert "model" in checkpoint


# --- registry ----------------------------------------------------------------


@pytest.fixture
def fake_models(tmp_path, monkeypatch):
    """Modelos falsos com checksums próprios; contam quantas vezes cada um é criado."""
    whisper_dir = tmp_path / "whisper"
    monkeypatch.setattr(registry, "WHISPER_MANIFEST", _write_model(whisper_dir, {"model.bin": b"w"}))
    vlibras_dir = tmp_path / "vlibras"
    monkeypatch.setattr(
        registry, "VLIBRAS_MANIFEST", _write_model(vlibras_dir, {"Checkpoints/checkpoint_best.pt": b"n"})
    )
    calls = {"whisper": 0, "translator": 0, "neural": 0}

    def count(name, value):
        def factory(*_args, **_kwargs):
            calls[name] += 1
            return value

        return factory

    monkeypatch.setattr(registry, "_create_whisper", count("whisper", "WHISPER"))
    monkeypatch.setattr(registry, "_create_translator", count("translator", "TRADUTOR"))
    monkeypatch.setattr(registry, "_attach_neural", count("neural", None))
    monkeypatch.setattr(safe_load, "install_strict_loader", lambda *_: None)
    signs_dir = Path(__file__).parent / "fixtures" / "signs"  # modelo pequeno de teste, com checksum próprio
    monkeypatch.setattr(registry, "SIGNS_MANIFEST", signs_dir / "signs.sha256")
    settings = make_settings(
        ML_PRELOAD=True, WHISPER_MODEL_DIR=whisper_dir, VLIBRAS_MODEL_DIR=vlibras_dir, SIGNS_MODEL_DIR=signs_dir
    )
    return settings, calls


def test_neural_desligado_por_padrao(fake_models):
    settings, calls = fake_models
    models = registry.load_models(settings)
    assert models.neural_enabled is False
    assert calls == {"whisper": 1, "translator": 1, "neural": 0}


def test_neural_liga_so_com_a_flag(fake_models):
    settings, calls = fake_models
    models = registry.load_models(settings.model_copy(update={"VLIBRAS_NEURAL_ENABLED": True}))
    assert models.neural_enabled is True
    assert calls["neural"] == 1


def test_checksum_errado_impede_o_startup(fake_models):
    settings, calls = fake_models
    (settings.WHISPER_MODEL_DIR / "model.bin").write_bytes(b"adulterado")
    with pytest.raises(registry.ModelLoadError, match="SHA-256"):
        registry.load_models(settings)
    assert calls["whisper"] == 0


def test_modelo_ausente_impede_o_startup(fake_models, tmp_path):
    settings, _ = fake_models
    with pytest.raises(registry.ModelLoadError, match="não encontrada"):
        registry.load_models(settings.model_copy(update={"WHISPER_MODEL_DIR": tmp_path / "nada"}))


async def test_lifespan_carrega_uma_vez_e_compartilha(fake_models):
    settings, calls = fake_models
    app: FastAPI = create_app(settings)

    @app.get("/_test/models")
    async def which(models: ModelsDep) -> dict[str, int]:
        return {"id": id(models)}

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as http:
            first = (await http.get("/_test/models")).json()
            second = (await http.get("/_test/models")).json()
    assert first == second
    assert calls["whisper"] == 1 and calls["translator"] == 1


async def test_sem_modelos_carregados_responde_503(client, app):
    @app.get("/_test/models")
    async def which(models: ModelsDep) -> dict[str, str]:
        return {"ok": "sim"}

    response = await client.get("/_test/models")
    assert response.status_code == 503
