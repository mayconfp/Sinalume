"""Modelos de IA, carregados uma vez no lifespan da API.

- Sem download em runtime: os modelos ficam em WHISPER_MODEL_DIR e VLIBRAS_MODEL_DIR,
  baixados antes, com commit fixado. Se faltar algum arquivo, a API não sobe.
- Todo arquivo de modelo tem o SHA-256 conferido antes de carregar (src/ml/checksums/).
- O modo neural do VLIBRAS só carrega se VLIBRAS_NEURAL_ENABLED=true, pelo loader estrito.
- O mapa NFC → nome exato do sinal vem do manifesto versionado dos bundles (não precisa dos bundles).
"""

import logging
import threading
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from src.core.config import BACKEND_DIR, Settings
from src.ml import safe_load

logger = logging.getLogger("src.ml")

WHISPER_MANIFEST = safe_load.CHECKSUMS_DIR / "whisper-small.sha256"
VLIBRAS_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-v1.3.4.sha256"
# Pickles que vêm dentro do próprio pacote vlibras-translator (tagger.pkl, via joblib).
VLIBRAS_PACKAGE_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-translator-1.3.3-package.sha256"
# Nomes dos 23.397 sinais (bundles) do VLibras. 90 estão em NFD; a glosa precisa do nome exato.
BUNDLES_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-bundles-2018.3.1-BR.sha256"


class ModelLoadError(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelRegistry:
    whisper: Any
    translator: Any
    neural_enabled: bool
    # NFC do nome → nome exato do bundle (como está no manifesto).
    bundle_index: Mapping[str, str] = field(default_factory=dict)
    # O Translator do vlibras guarda o estado da frase em atributos: uma tradução por vez.
    translator_lock: threading.Lock = field(default_factory=threading.Lock, compare=False)


def load_bundle_index(manifest: Path = BUNDLES_MANIFEST) -> dict[str, str]:
    """Mapa NFC → nome exato. Fail-closed se dois nomes tiverem o mesmo NFC (o sinal seria ambíguo)."""
    try:
        names = safe_load.read_manifest(manifest)
    except (OSError, safe_load.ChecksumError) as exc:
        raise ModelLoadError(f"Manifesto dos sinais inválido ({manifest.name})") from exc
    index: dict[str, str] = {}
    for name in names:
        key = unicodedata.normalize("NFC", name)
        if key in index and index[key] != name:
            raise ModelLoadError(f"Manifesto dos sinais: dois nomes com o mesmo NFC ({ascii(key)})")
        index[key] = name
    return index


def _vlibras_package_dir() -> Path:
    spec = find_spec("vlibras_translator")
    if spec is None or spec.origin is None:
        raise ModelLoadError("Pacote vlibras_translator não encontrado")
    return Path(spec.origin).resolve().parent


def _create_whisper(model_dir: Path) -> Any:
    from faster_whisper import WhisperModel

    return WhisperModel(str(model_dir), device="cpu", compute_type="int8")


def _create_translator() -> Any:
    from vlibras_translator.translate import Translator

    return Translator()


def _attach_neural(translator: Any, model_dir: Path) -> None:
    from vlibras_translator.neural import DeepTranslation

    translator.dl = DeepTranslation(force_model_dir=str(model_dir))


def _shown(path: Path) -> str:
    """Caminho relativo a backend/ para o log (sem o caminho absoluto da máquina)."""
    try:
        return path.resolve().relative_to(BACKEND_DIR).as_posix()
    except ValueError:
        return path.name


def _verify(model_dir: Path, manifest: Path, label: str) -> None:
    if not model_dir.is_dir():
        raise ModelLoadError(f"{label}: pasta do modelo não encontrada ({model_dir.name})")
    try:
        safe_load.verify_checksums(model_dir, manifest)
    except safe_load.ChecksumError as exc:
        raise ModelLoadError(f"{label}: {exc}") from exc


def load_models(settings: Settings) -> ModelRegistry:
    _verify(settings.WHISPER_MODEL_DIR, WHISPER_MANIFEST, "Whisper")
    whisper = _create_whisper(settings.WHISPER_MODEL_DIR)
    logger.info("Whisper carregado de %s", _shown(settings.WHISPER_MODEL_DIR))

    _verify(_vlibras_package_dir(), VLIBRAS_PACKAGE_MANIFEST, "vlibras-translator")
    translator = _create_translator()
    logger.info("Tradutor por regras carregado")

    if settings.VLIBRAS_NEURAL_ENABLED:
        _verify(settings.VLIBRAS_MODEL_DIR, VLIBRAS_MANIFEST, "VLibras neural")
        safe_load.install_strict_loader(settings.VLIBRAS_MODEL_DIR, VLIBRAS_MANIFEST)
        _attach_neural(translator, settings.VLIBRAS_MODEL_DIR)
        logger.info("Modo neural carregado de %s", _shown(settings.VLIBRAS_MODEL_DIR))

    bundle_index = load_bundle_index()
    logger.info("Índice de sinais: %d nomes", len(bundle_index))

    return ModelRegistry(
        whisper=whisper,
        translator=translator,
        neural_enabled=settings.VLIBRAS_NEURAL_ENABLED,
        bundle_index=bundle_index,
    )
