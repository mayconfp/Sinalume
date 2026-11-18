"""Configuração do servidor do player (origem isolada do avatar). Validada no startup."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.config import BACKEND_DIR, PROJECT_ROOT, check_origin


class PlayerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore"
    )

    # Origem exata do app que pode embutir o player (frame-ancestors e alvo do postMessage).
    # Um valor por execução: dev http://localhost:5173; build http://localhost:8000.
    PLAYER_APP_ORIGIN: str = Field(min_length=1, max_length=256)
    PLAYER_TARGET_DIR: Path = BACKEND_DIR / "models" / "vlibras-player-webjs-5389767"
    PLAYER_BUNDLES_DIR: Path = BACKEND_DIR / "models" / "vlibras-bundles-2018.3.1" / "BR"

    @field_validator("PLAYER_APP_ORIGIN")
    @classmethod
    def _check_origin(cls, value: str) -> str:
        return check_origin(value)


@lru_cache
def get_player_settings() -> PlayerSettings:
    return PlayerSettings()  # type: ignore[call-arg]
