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

    # API: sinalume_app (privilégio mínimo). Migrações: sinalume_owner. Ver docs/architecture.md.
    DATABASE_URL: SecretStr
    DATABASE_MIGRATION_URL: SecretStr
    # Pool por processo. O CONNECTION LIMIT do sinalume_app (docker/postgres/init/01-roles.sh) é
    # API_WORKERS x (DB_POOL_SIZE + DB_MAX_OVERFLOW) + margem pequena (conferido em teste).
    DB_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DB_MAX_OVERFLOW: int = Field(default=5, ge=0, le=50)
    DB_POOL_TIMEOUT_SECONDS: int = Field(default=10, ge=1, le=60)

    # Auth (ver docs/architecture.md)
    APP_PUBLIC_URL: str = Field(min_length=1, max_length=256)
    JWT_ISSUER: str = Field(default="sinalume-api", min_length=1, max_length=64)
    JWT_AUDIENCE: str = Field(default="sinalume-app", min_length=1, max_length=64)
    ACCESS_TOKEN_TTL_MINUTES: int = Field(default=10, ge=1, le=30)
    REFRESH_TOKEN_TTL_DAYS: int = Field(default=14, ge=1, le=30)  # a função do banco recusa > 30
    ACCOUNT_DELETION_GRACE_DAYS: int = Field(default=30, ge=1, le=365)
    TERMS_VERSION: str = Field(default="2026-11", min_length=1, max_length=32)
    AUTH_LOGIN_RATE_LIMIT: str = Field(default="10/minute", max_length=64)
    AUTH_REGISTER_RATE_LIMIT: str = Field(default="5/hour", max_length=64)
    AUTH_FORGOT_RATE_LIMIT: str = Field(default="3/hour", max_length=64)
    AUTH_REFRESH_RATE_LIMIT: str = Field(default="30/minute", max_length=64)

    # E-mail transacional (dev: Mailpit). Em produção, STARTTLS obrigatório.
    SMTP_HOST: str = Field(default="127.0.0.1", min_length=1, max_length=255)
    SMTP_PORT: int = Field(default=1025, ge=1, le=65535)
    SMTP_USER: str = Field(default="", max_length=255)
    SMTP_PASSWORD: SecretStr = SecretStr("")
    SMTP_FROM: str = Field(default="no-reply@sinalume.local", min_length=3, max_length=254)
    SMTP_STARTTLS: bool = False
    SMTP_TIMEOUT_SECONDS: int = Field(default=10, ge=1, le=60)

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

    @field_validator("APP_PUBLIC_URL")
    @classmethod
    def _check_public_url(cls, value: str) -> str:
        # Base fixa dos links de e-mail (nunca o Host da requisição: anti host-header injection).
        if not value.startswith(("http://", "https://")) or value.endswith("/"):
            raise ValueError("use http(s)://host[:porta], sem '/' no final")
        return value

    @field_validator(
        "RATE_LIMIT_DEFAULT",
        "AUTH_LOGIN_RATE_LIMIT",
        "AUTH_REGISTER_RATE_LIMIT",
        "AUTH_FORGOT_RATE_LIMIT",
        "AUTH_REFRESH_RATE_LIMIT",
    )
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


SUPERUSER_NAMES = {"postgres"}


def _database_problems(settings: Settings) -> list[str]:
    """As mensagens citam só nomes de variáveis e de usuários, nunca a URL (que tem senha)."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    try:
        app_url = make_url(settings.DATABASE_URL.get_secret_value())
        migration_url = make_url(settings.DATABASE_MIGRATION_URL.get_secret_value())
    except ArgumentError:
        return ["DATABASE_URL/DATABASE_MIGRATION_URL: formato inválido"]
    problems = []
    for name, url in (("DATABASE_URL", app_url), ("DATABASE_MIGRATION_URL", migration_url)):
        if url.drivername != "postgresql+asyncpg":
            problems.append(f"{name}: use o driver postgresql+asyncpg")
    if app_url == migration_url or app_url.username == migration_url.username:
        problems.append("DATABASE_URL e DATABASE_MIGRATION_URL precisam usar usuários diferentes")
    if (app_url.username or "") in SUPERUSER_NAMES:
        problems.append("DATABASE_URL: a API não pode conectar como superusuário")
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

    problems.extend(_database_problems(settings))

    if settings.is_production:
        if any(not origin.startswith("https://") for origin in settings.CORS_ALLOWED_ORIGINS):
            problems.append("CORS_ALLOWED_ORIGINS: em produção, só origens https://")
        if not settings.REDIS_URL.startswith(("redis://", "rediss://")):
            problems.append("REDIS_URL: em produção, precisa ser uma URL redis:// ou rediss://")
        if not settings.APP_PUBLIC_URL.startswith("https://"):
            problems.append("APP_PUBLIC_URL: em produção, precisa ser https://")
        if not settings.SMTP_STARTTLS:
            problems.append("SMTP_STARTTLS: em produção, o envio de e-mail exige TLS")

    if problems:
        raise ConfigError("Configuração inválida:\n- " + "\n- ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
