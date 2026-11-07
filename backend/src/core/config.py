"""Configuração da API, validada no startup.

Os segredos são `SecretStr` e só são conferidos por `validate_critical_secrets()`,
que monta mensagens próprias: o `ValidationError` do Pydantic inclui o valor
recebido (`input_value`) e poderia vazar o segredo no log.
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from cryptography.fernet import Fernet, MultiFernet
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent

MIN_SECRET_LENGTH = 32
MIN_DISTINCT_CHARS = 10
WEAK_TERMS = (
    "secret",
    "segredo",
    "password",
    "senha",
    "changeme",
    "change_me",
    "example",
    "exemplo",
    "default",
    "123456",
    "qwerty",
    "admin",
)


class ConfigError(RuntimeError):
    """Configuração inválida. A mensagem nunca contém valores de segredos."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        # O .env é compartilhado com outros serviços (agent/, LiveKit...):
        # variáveis desconhecidas são ignoradas, as declaradas são estritas.
        extra="ignore",
    )

    ENVIRONMENT: Literal["development", "test", "production"]
    CORS_ALLOWED_ORIGINS: Annotated[list[str], NoDecode]
    REDIS_URL: str = Field(min_length=1, max_length=512)

    JWT_SECRET_KEY: SecretStr
    CSRF_SECRET_KEY: SecretStr
    HMAC_SECRET_KEY: SecretStr
    FERNET_KEYS: SecretStr

    MAX_BODY_BYTES: int = Field(default=1_048_576, ge=1_024, le=50 * 1_048_576)
    RATE_LIMIT_DEFAULT: str = Field(default="60/minute", max_length=64)

    ML_PRELOAD: bool = True
    VLIBRAS_NEURAL_ENABLED: bool = False
    WHISPER_MODEL_DIR: Path = BACKEND_DIR / "models" / "whisper-small"
    VLIBRAS_MODEL_DIR: Path = BACKEND_DIR / "models" / "vlibras-v1.3.4"

    @field_validator("CORS_ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("CORS_ALLOWED_ORIGINS")
    @classmethod
    def _check_origins(cls, origins: list[str]) -> list[str]:
        if not origins:
            raise ValueError("informe ao menos uma origem")
        for origin in origins:
            if origin == "*" or "*" in origin:
                raise ValueError("curinga '*' não é permitido")
            if not origin.startswith(("http://", "https://")):
                raise ValueError("origem precisa começar com http:// ou https://")
            if origin.endswith("/"):
                raise ValueError("origem não pode terminar com '/'")
        return origins

    @field_validator("RATE_LIMIT_DEFAULT")
    @classmethod
    def _check_rate_limit(cls, value: str) -> str:
        from limits import parse

        parse(value)  # ValueError se a sintaxe for inválida (ex.: "60/minute")
        return value

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    @property
    def rate_limit_storage_uri(self) -> str:
        # memory:// só nos testes; nos outros ambientes o limite precisa valer
        # entre os workers, então fica no Redis. "async+": storage assíncrono do `limits`.
        return "async+memory://" if self.ENVIRONMENT == "test" else f"async+{self.REDIS_URL}"


def _secret_problems(name: str, value: str) -> list[str]:
    problems = []
    if len(value) < MIN_SECRET_LENGTH:
        problems.append(f"{name}: muito curto (mínimo {MIN_SECRET_LENGTH} caracteres)")
    if len(set(value)) < MIN_DISTINCT_CHARS:
        problems.append(f"{name}: pouca variedade de caracteres")
    lowered = value.lower()
    if any(term in lowered for term in WEAK_TERMS):
        problems.append(f"{name}: contém um termo fraco ou de exemplo")
    return problems


def _fernet_problems(value: str) -> list[str]:
    keys = [key.strip() for key in value.split(",") if key.strip()]
    if not keys:
        return ["FERNET_KEYS: nenhuma chave informada"]
    problems = []
    for position, key in enumerate(keys, start=1):
        try:
            Fernet(key)
        except (ValueError, TypeError):
            problems.append(
                f"FERNET_KEYS: a chave {position} não é uma chave Fernet válida "
                "(gere com Fernet.generate_key())"
            )
    if len(set(keys)) != len(keys):
        problems.append("FERNET_KEYS: há chaves repetidas")
    if not problems:
        MultiFernet([Fernet(key) for key in keys])
    return problems


def validate_critical_secrets(settings: Settings) -> None:
    """Confere segredos e regras de produção. Reporta todos os problemas de uma vez."""
    problems: list[str] = []
    secrets = {
        "JWT_SECRET_KEY": settings.JWT_SECRET_KEY.get_secret_value(),
        "CSRF_SECRET_KEY": settings.CSRF_SECRET_KEY.get_secret_value(),
        "HMAC_SECRET_KEY": settings.HMAC_SECRET_KEY.get_secret_value(),
    }
    for name, value in secrets.items():
        problems.extend(_secret_problems(name, value))

    values = list(secrets.values())
    if len(set(values)) != len(values):
        problems.append("JWT_SECRET_KEY, CSRF_SECRET_KEY e HMAC_SECRET_KEY precisam ser diferentes")

    problems.extend(_fernet_problems(settings.FERNET_KEYS.get_secret_value()))

    if settings.is_production:
        if any(not origin.startswith("https://") for origin in settings.CORS_ALLOWED_ORIGINS):
            problems.append("CORS_ALLOWED_ORIGINS: em produção, só origens https://")
        if not settings.REDIS_URL.startswith(("redis://", "rediss://")):
            problems.append("REDIS_URL: em produção, precisa ser uma URL redis:// ou rediss://")

    if problems:
        raise ConfigError("Configuração inválida:\n- " + "\n- ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
