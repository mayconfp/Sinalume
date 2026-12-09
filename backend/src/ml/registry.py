"""Modelos de IA, carregados uma vez no lifespan da API.

- Sem download em runtime: os modelos ficam em WHISPER_MODEL_DIR e VLIBRAS_MODEL_DIR,
  baixados antes, com commit fixado. Se faltar algum arquivo, a API não sobe.
- Todo arquivo de modelo tem o SHA-256 conferido antes de carregar (src/ml/checksums/).
- O modo neural do VLIBRAS só carrega se VLIBRAS_NEURAL_ENABLED=true, pelo loader estrito.
- O mapa NFC → nome exato do sinal vem do manifesto versionado dos bundles (não precisa dos bundles).
- O classificador de sinais (SIGNS_MODEL_DIR) é exportado do treino (`python -m treino.exportar_signs`):
  dois `.npz` só com arrays, lidos sem pickle, e o `signs.json` (docs/machine-learning.md).
- A voz do Piper (PIPER_MODEL_DIR) é um `.onnx` com o `.onnx.json`, conferidos como os outros.
- Os `.task` do MediaPipe (MEDIAPIPE_MODEL_DIR), só com SIGNS_LIVE_ENABLED: lidos para a memória e
  conferidos pelo SHA-256 dos próprios bytes; cada sessão de /signs/ao-vivo cria os modelos dela daqui.
"""

import hashlib
import hmac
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

WHISPER_MANIFEST = safe_load.CHECKSUMS_DIR / "whisper-large-v3-turbo.sha256"
VLIBRAS_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-v1.3.4.sha256"
# Pickles que vêm dentro do próprio pacote vlibras-translator (tagger.pkl, via joblib).
VLIBRAS_PACKAGE_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-translator-1.3.3-package.sha256"
# Nomes dos 23.397 sinais (bundles) do VLibras. 90 estão em NFD; a glosa precisa do nome exato.
BUNDLES_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-bundles-2018.3.1-BR.sha256"
SIGNS_MANIFEST = safe_load.CHECKSUMS_DIR / "signs.sha256"
# Voz do Piper (ONNX, sem pickle) e a configuração dela.
PIPER_MANIFEST = safe_load.CHECKSUMS_DIR / "piper-pt_BR-faber-medium.sha256"
PIPER_VOICE_FILE = "pt_BR-faber-medium.onnx"
# Os mesmos .task do treino e do navegador (src/web/frontend.py serve os mesmos arquivos).
MEDIAPIPE_MANIFEST = safe_load.CHECKSUMS_DIR / "mediapipe-tasks.sha256"
# Classificador de injeção do assistente (Llama Prompt Guard 2 86M em ONNX, exportado por
# training/scripts/exportar_prompt_guard.py). O manifesto entra junto com a primeira exportação.
PROMPT_GUARD_MANIFEST = safe_load.CHECKSUMS_DIR / "prompt-guard-2-86m.sha256"


class ModelLoadError(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelRegistry:
    # None com a transcrição remota (TRANSCRIPTION_PROVIDER=groq).
    whisper: Any
    translator: Any
    neural_enabled: bool
    # NFC do nome → nome exato do bundle (como está no manifesto).
    bundle_index: Mapping[str, str] = field(default_factory=dict)
    # O Translator do vlibras guarda o estado da frase em atributos: uma tradução por vez.
    translator_lock: threading.Lock = field(default_factory=threading.Lock, compare=False)
    # Classificador de sinais (src/module/signs/gru.py); None só nos testes que não usam sinais.
    signs: Any = None
    # Voz do Piper (src/module/tts/); None com TTS_ENABLED=false e nos testes que não usam a voz.
    tts: Any = None
    # O fonemizador (espeak-ng) tem estado global em C: uma síntese por vez.
    tts_lock: threading.Lock = field(default_factory=threading.Lock, compare=False)
    # Bytes dos .task do MediaPipe (nome → conteúdo); None com SIGNS_LIVE_ENABLED=false.
    mediapipe: Mapping[str, bytes] | None = None
    # Classificador de injeção do assistente (src/module/assistant/classificador.py); None se desligado.
    prompt_guard: Any = None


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


def _create_signs(model_dir: Path) -> Any:
    from src.module.signs.gru import ModeloInvalido, carregar

    try:
        return carregar(model_dir)
    except ModeloInvalido as exc:
        raise ModelLoadError(f"Sinais: {exc}") from exc


def load_prompt_guard(model_dir: Path, manifest: Path = PROMPT_GUARD_MANIFEST) -> Any:
    """Confere o SHA-256 de cada arquivo e carrega. Sem manifesto, sem pasta ou com formato inesperado, a
    API não sobe: com o classificador ligado, o assistente nunca roda sem ele."""
    from src.module.assistant.classificador import ClassificadorInvalido, carregar

    if not manifest.is_file():
        raise ModelLoadError("Classificador de injeção: manifesto de checksums não encontrado")
    _verify(model_dir, manifest, "Classificador de injeção")
    try:
        return carregar(model_dir)
    except ClassificadorInvalido as exc:
        raise ModelLoadError(f"Classificador de injeção: {exc}") from exc


def load_mediapipe_tasks(model_dir: Path, manifest: Path = MEDIAPIPE_MANIFEST) -> dict[str, bytes]:
    """Os 3 .task na memória, cada um conferido pelo SHA-256 dos bytes lidos (sem janela entre conferir e
    carregar). Falta ou diferença impede o startup."""
    from src.module.signs.extrator import TAREFAS

    try:
        expected = safe_load.read_manifest(manifest)
    except (OSError, safe_load.ChecksumError) as exc:
        raise ModelLoadError("MediaPipe: manifesto inválido") from exc
    tasks: dict[str, bytes] = {}
    for name in TAREFAS:
        digest = expected.get(name)
        path = model_dir / name
        if digest is None or not path.is_file():
            raise ModelLoadError(f"MediaPipe: {name} não encontrado")
        data = path.read_bytes()
        if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
            raise ModelLoadError(f"MediaPipe: checksum de {name} não confere")
        tasks[name] = data
    return tasks


def _create_tts(model_dir: Path) -> Any:
    from piper import PiperVoice

    voice_file = model_dir / PIPER_VOICE_FILE
    return PiperVoice.load(voice_file, config_path=voice_file.with_name(voice_file.name + ".json"))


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
    # Com a transcrição remota, o Whisper local nem é carregado (2 a 3 GB de RAM a menos).
    whisper = None
    if settings.TRANSCRIPTION_PROVIDER == "local":
        _verify(settings.WHISPER_MODEL_DIR, WHISPER_MANIFEST, "Whisper")
        whisper = _create_whisper(settings.WHISPER_MODEL_DIR)
        logger.info("Whisper carregado de %s", _shown(settings.WHISPER_MODEL_DIR))
    else:
        logger.info("Transcrição remota (%s): Whisper local não carregado", settings.TRANSCRIPTION_PROVIDER)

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

    _verify(settings.SIGNS_MODEL_DIR, SIGNS_MANIFEST, "Sinais")
    signs = _create_signs(settings.SIGNS_MODEL_DIR)
    logger.info("Classificador de sinais carregado de %s", _shown(settings.SIGNS_MODEL_DIR))

    tts = None
    if settings.TTS_ENABLED:
        _verify(settings.PIPER_MODEL_DIR, PIPER_MANIFEST, "Voz (Piper)")
        tts = _create_tts(settings.PIPER_MODEL_DIR)
        logger.info("Voz carregada de %s", _shown(settings.PIPER_MODEL_DIR))
    else:
        logger.info("Voz desligada (TTS_ENABLED=false)")

    mediapipe = None
    if settings.SIGNS_LIVE_ENABLED:
        mediapipe = load_mediapipe_tasks(settings.MEDIAPIPE_MODEL_DIR)
        logger.info("MediaPipe para a extração no servidor carregado de %s", _shown(settings.MEDIAPIPE_MODEL_DIR))

    prompt_guard = None
    if settings.ASSISTANT_ENABLED and settings.ASSISTANT_PROMPT_GUARD_ENABLED:
        prompt_guard = load_prompt_guard(settings.PROMPT_GUARD_MODEL_DIR)
        logger.info("Classificador de injeção carregado de %s", _shown(settings.PROMPT_GUARD_MODEL_DIR))

    return ModelRegistry(
        whisper=whisper,
        translator=translator,
        neural_enabled=settings.VLIBRAS_NEURAL_ENABLED,
        bundle_index=bundle_index,
        signs=signs,
        tts=tts,
        mediapipe=mediapipe,
        prompt_guard=prompt_guard,
    )
