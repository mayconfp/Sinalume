"""Carregamento seguro de modelos (trazido de spikes/voz_libras/safe_load.py).

- Confere o SHA-256 de cada arquivo do modelo antes de carregar.
- Carrega checkpoints só com torch.load(weights_only=True). Nunca com weights_only=False.
- Substitui o `_load_checkpoint` do vlibras-translator, que tem um fallback com
  weights_only=False. Aqui não existe fallback: se falhar, o erro sobe.
"""

import argparse
import hashlib
import re
import sys
import types
from pathlib import Path

CHECKSUMS_DIR = Path(__file__).resolve().parent / "checksums"
NEURAL_CHECKPOINT = Path("Checkpoints") / "checkpoint_best.pt"

# Única classe extra liberada no unpickler: só guarda atributos, não executa código.
ALLOWED_GLOBALS = [argparse.Namespace]

_MANIFEST_LINE = re.compile(r"([0-9a-f]{64}) \*?(\S+)")

# Modelo neural registrado por install_strict_loader().
_neural_model_dir: Path | None = None
_neural_manifest: Path | None = None


class ChecksumError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(manifest: Path) -> dict[str, str]:
    expected: dict[str, str] = {}
    for number, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        match = _MANIFEST_LINE.fullmatch(line.strip())
        if not match:
            raise ChecksumError(f"{manifest.name}: linha {number} inválida")
        digest, name = match.groups()
        expected[name] = digest
    if not expected:
        raise ChecksumError(f"{manifest.name}: vazio")
    return expected


def verify_checksums(model_dir: Path, manifest: Path) -> None:
    root = model_dir.resolve()
    for name, digest in read_manifest(manifest).items():
        path = (root / name).resolve()
        if root not in path.parents:
            raise ChecksumError(f"Caminho fora da pasta do modelo: {name}")
        if not path.is_file():
            raise ChecksumError(f"Arquivo do modelo não encontrado: {name}")
        if sha256_file(path) != digest:
            raise ChecksumError(f"SHA-256 diferente em {name}")


def torch_load_weights_only(path: Path) -> dict:
    """torch.load só com weights_only=True. Sem try/except: o erro sobe."""
    import torch

    with torch.serialization.safe_globals(ALLOWED_GLOBALS):
        return torch.load(path, map_location="cpu", weights_only=True)


def strict_load_checkpoint(checkpoint_path: str | Path) -> dict:
    """Substituto do `_load_checkpoint` do pacote, sem fallback inseguro."""
    if _neural_model_dir is None or _neural_manifest is None:
        raise ChecksumError("Loader estrito sem modelo registrado")
    path = Path(checkpoint_path).resolve()
    if path != (_neural_model_dir / NEURAL_CHECKPOINT).resolve():
        raise ChecksumError(f"Checkpoint sem checksum registrado: {path.name}")
    verify_checksums(_neural_model_dir, _neural_manifest)
    return torch_load_weights_only(path)


def _install_windows_compat() -> None:
    """O pacote importa `resource` e lê /proc só para medir memória (Linux).

    No Windows: módulo `resource` vazio só para o import, e as duas medições de
    memória devolvem 0. Não muda a tradução. Em Linux não faz nada.
    """
    if sys.platform != "win32" or "resource" in sys.modules:
        return
    sys.modules["resource"] = types.ModuleType("resource")
    from vlibras_translator.pure_torch_lightconv import translator as lc

    cls = lc.CPUTranslationModel
    cls._current_rss_megabytes = staticmethod(lambda: 0.0)
    cls._peak_rss_megabytes = staticmethod(lambda: 0.0)


def install_strict_loader(model_dir: Path, manifest: Path) -> None:
    """Registra o modelo neural e troca o loader do pacote pelo estrito."""
    global _neural_model_dir, _neural_manifest
    _install_windows_compat()
    from vlibras_translator.pure_torch_lightconv import translator as lc

    targets = [
        obj for obj in vars(lc).values() if isinstance(obj, type) and "_load_checkpoint" in vars(obj)
    ]
    if len(targets) != 1:
        raise RuntimeError(f"Esperava 1 classe com _load_checkpoint, achei {len(targets)}")
    _neural_model_dir = model_dir
    _neural_manifest = manifest
    targets[0]._load_checkpoint = staticmethod(strict_load_checkpoint)
