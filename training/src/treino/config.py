"""Onde ficam os dados do treino: sempre em SINALUME_DATA_DIR, fora do repositório."""

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
TRAINING_ROOT = REPO_ROOT / "training"
CHECKSUMS = TRAINING_ROOT / "checksums"
ENV_VAR = "SINALUME_DATA_DIR"

PASTAS_LANDMARKS = {1: "landmarks", 2: "landmarks-v2", 3: "landmarks-v3", 4: "landmarks-v4"}
"""Uma pasta (e um manifesto) por versão do extrator: os .npz de uma versão nunca sobrescrevem os de
outra. As versões anteriores ficam guardadas."""
VERSAO_LANDMARKS = 4
"""A versão que a extração grava e o treino lê. Igual a treino.landmarks.VERSAO_EXTRATOR (um teste confere)."""


def landmarks_dir(base: Path, versao: int = VERSAO_LANDMARKS) -> Path:
    return base / PASTAS_LANDMARKS[versao]


class ConfigError(RuntimeError):
    pass


def _from_env_file(env_file: Path) -> str | None:
    """Lê só a linha SINALUME_DATA_DIR do .env da raiz (sem carregar os outros segredos)."""
    if not env_file.is_file():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == ENV_VAR:
            return value.strip().strip('"').strip("'") or None
    return None


def check_outside_repo(path: Path, repo: Path = REPO_ROOT) -> Path:
    resolved = path.resolve()
    if resolved == repo.resolve() or resolved.is_relative_to(repo.resolve()):
        raise ConfigError(f"{ENV_VAR} não pode ficar dentro do repositório: {resolved}")
    return resolved


def data_dir(env_file: Path | None = None) -> Path:
    raw = os.environ.get(ENV_VAR) or _from_env_file(env_file or REPO_ROOT / ".env")
    if not raw:
        raise ConfigError(f"defina {ENV_VAR} no .env (pasta de dados fora do repositório)")
    path = check_outside_repo(Path(raw))
    path.mkdir(parents=True, exist_ok=True)
    return path
