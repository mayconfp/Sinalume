"""Configuração da API, validada no startup.

Os segredos são `SecretStr` e só são conferidos por `validate_critical_secrets()`,
que monta mensagens próprias: o `ValidationError` do Pydantic inclui o valor
recebido (`input_value`) e poderia vazar o segredo no log.
"""

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from cryptography.fernet import Fernet, MultiFernet
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent

# Teto absoluto do GLOSS_MAX_CHARS (também o max_length do schema de entrada da glosa).
GLOSS_MAX_CHARS_LIMIT = 2_000
# Teto do texto da voz (tts/): o schema de entrada recusa acima disto, e TTS_MAX_CHARS fica abaixo.
TTS_MAX_CHARS_LIMIT = 1_000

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


def check_origin(value: str) -> str:
    """Só a origem: http(s)://host[:porta], sem caminho, sem '/' no final e sem caracteres especiais."""
    scheme, sep, rest = value.partition("://")
    if scheme not in ("http", "https") or not sep or not rest:
        raise ValueError("use http(s)://host[:porta]")
    if any(char in rest for char in "/?#@*\\ \"'<>;,") or rest.endswith(":"):
        raise ValueError("só a origem: http(s)://host[:porta], sem caminho nem '/' no final")
    return value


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
    # Rotas do MFA (login em dois passos, cadastro, desativação), por IP e por usuário.
    AUTH_MFA_RATE_LIMIT: str = Field(default="10/minute", max_length=64)
    # Exportar os próprios dados (LGPD, art. 18): por usuário e por IP.
    AUTH_EXPORT_RATE_LIMIT: str = Field(default="5/hour", max_length=64)
    # Cadastro e "esqueci a senha" respondem sempre depois deste tempo, exista ou não o e-mail
    # (anti-enumeração por tempo). Sem valor que desligue: o mínimo aceito é 100 ms.
    AUTH_MIN_RESPONSE_MS: int = Field(default=400, ge=100, le=2_000)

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

    # Build do front servido pela própria API (ver docs/architecture.md). Sem valor, não serve.
    FRONTEND_DIST_DIR: Path | None = None
    # Origem do servidor do player (frame-src do CSP do app e destino do postMessage).
    PLAYER_ORIGIN: str | None = Field(default=None, max_length=256)
    # IPs de proxies confiáveis para X-Forwarded-For (uvicorn). Vazio: sem proxy, o header é ignorado.
    FORWARDED_ALLOW_IPS: Annotated[list[str], NoDecode] = Field(default_factory=list)

    ML_PRELOAD: bool = True
    # Só carrega o modelo neural. O modo usado nas rotas é o GLOSS_DEFAULT_MODE.
    VLIBRAS_NEURAL_ENABLED: bool = False
    # Inferência num executor próprio (ver docs/ai-and-translation.md).
    ML_MAX_WORKERS: int = Field(default=2, ge=1, le=8)

    # speech/ (áudio → texto). O corpo é lido só em memória.
    SPEECH_MAX_BYTES: int = Field(default=8 * 1_048_576, ge=1_024, le=50 * 1_048_576)
    SPEECH_MAX_SECONDS: float = Field(default=30.0, ge=1.0, le=120.0)
    SPEECH_MAX_TEXT_CHARS: int = Field(default=2_000, ge=100, le=10_000)
    SPEECH_TIMEOUT_SECONDS: float = Field(default=30.0, ge=1.0, le=300.0)
    SPEECH_RATE_LIMIT: str = Field(default="10/minute", max_length=64)
    # Retenção agendada (docs/architecture.md): sessões, tokens e chamadas vencidos
    # há mais deste prazo são apagados. 0 em RETENTION_INTERVAL_HOURS desliga a agenda (fica o script).
    DATA_RETENTION_DAYS: int = Field(default=30, ge=1, le=3650)
    RETENTION_INTERVAL_HOURS: float = Field(default=6.0, ge=0.0, le=168.0)
    # Quem transcreve (docs/architecture.md). "groq" manda a voz para fora do Brasil
    # (LGPD, art. 33): só com a política de privacidade citando o provedor.
    TRANSCRIPTION_PROVIDER: Literal["local", "groq"] = "local"
    GROQ_API_KEY: SecretStr = SecretStr("")
    GROQ_TIMEOUT_SECONDS: float = Field(default=15.0, ge=1.0, le=60.0)
    # Sinais (docs/machine-learning.md): uma requisição por sinal recortado na câmera
    SIGNS_RATE_LIMIT: str = Field(default="2/second", max_length=64)
    SIGNS_HOURLY_LIMIT: str = Field(default="600/hour", max_length=64)
    SIGNS_TIMEOUT_SECONDS: float = Field(default=5.0, ge=0.5, le=60.0)
    # Classificar no aparelho (docs/machine-learning.md): os pesos vão ao navegador só com login, com
    # limite próprio e só de modelo com todas as licenças redistribuíveis. Desligado, o navegador manda o
    # tensor para POST /signs/classificar, como antes.
    SIGNS_BROWSER_ENABLED: bool = True
    SIGNS_WEIGHTS_RATE_LIMIT: str = Field(default="20/hour", max_length=64)
    # Guia "Sinais que eu reconheço": a lista dos sinais do modelo e como o avatar mostra cada um.
    SIGNS_VOCAB_RATE_LIMIT: str = Field(default="30/minute", max_length=64)
    # Extração no servidor quando o aparelho está lento (docs/balanceamento.md): WebSocket /signs/ao-vivo.
    # A imagem fica só na memória durante o quadro. Cada sessão ocupa os modelos dela e CPU: o limite é por
    # processo da API. Desligado, a página segue sempre no aparelho.
    SIGNS_LIVE_ENABLED: bool = True
    SIGNS_LIVE_MAX_SESSIONS: int = Field(default=2, ge=1, le=64)
    SIGNS_LIVE_RATE_LIMIT: str = Field(default="12/minute", max_length=64)
    SIGNS_LIVE_MAX_FPS: int = Field(default=15, ge=1, le=30)
    SIGNS_LIVE_IDLE_SECONDS: float = Field(default=15.0, ge=2.0, le=120.0)
    SIGNS_LIVE_MAX_SECONDS: int = Field(default=600, ge=30, le=3600)
    SIGNS_LIVE_FRAME_TIMEOUT_SECONDS: float = Field(default=3.0, ge=0.5, le=30.0)

    # tts/ (frase → voz, Piper local; docs/architecture.md). Sem TTS_ENABLED, a rota responde 503.
    TTS_ENABLED: bool = True
    TTS_MAX_CHARS: int = Field(default=300, ge=20, le=TTS_MAX_CHARS_LIMIT)
    TTS_TIMEOUT_SECONDS: float = Field(default=10.0, ge=1.0, le=60.0)
    TTS_RATE_LIMIT: str = Field(default="20/minute", max_length=64)

    # gloss/ (texto → glosa)
    GLOSS_MAX_CHARS: int = Field(default=500, ge=10, le=GLOSS_MAX_CHARS_LIMIT)
    GLOSS_TIMEOUT_SECONDS: float = Field(default=5.0, ge=0.5, le=60.0)
    GLOSS_RATE_LIMIT: str = Field(default="30/minute", max_length=64)
    GLOSS_DEFAULT_MODE: Literal["regras", "neural"] = "regras"

    # translation/ (glosa → frase, via LLM; docs/ai-and-translation.md). Sem LLM_PROVIDER, a rota responde 503.
    LLM_PROVIDER: Literal["openai"] | None = None
    LLM_API_KEY: SecretStr = SecretStr("")
    LLM_MODEL: str = Field(default="", max_length=64)
    LLM_REASONING_EFFORT: Literal["minimal", "low", "medium", "high"] | None = None
    LLM_TIMEOUT_SECONDS: float = Field(default=10.0, ge=1.0, le=60.0)
    LLM_MAX_TOKENS: int = Field(default=300, ge=50, le=4_000)
    # Teto de gasto em tokens (somados do `usage` de cada resposta), por usuário e por dia.
    LLM_USER_BUDGET_LIMIT: int = Field(default=100_000, ge=1_000, le=10_000_000)
    # Soma de todos os usuários por dia: protege contra muitas contas.
    LLM_GLOBAL_DAILY_TOKENS: int = Field(default=2_000_000, ge=10_000, le=1_000_000_000)
    TRANSLATION_RATE_LIMIT: str = Field(default="20/minute", max_length=64)

    # assistant/ (ajuda com sinais, com Agno; docs/adr/011-assistente-com-agno.md). Usa a LLM_API_KEY.
    # Desligado, a rota responde 503. Tetos de gasto separados dos da tradução.
    ASSISTANT_ENABLED: bool = False
    ASSISTANT_MODEL: str = Field(default="", max_length=64)
    ASSISTANT_TIMEOUT_SECONDS: float = Field(default=15.0, ge=2.0, le=20.0)
    ASSISTANT_MAX_TOKENS: int = Field(default=400, ge=100, le=600)
    # Chamadas de ferramenta por pergunta; os pedidos ao modelo param em ASSISTANT_TOOL_CALL_LIMIT + 2.
    ASSISTANT_TOOL_CALL_LIMIT: int = Field(default=3, ge=1, le=5)
    ASSISTANT_USER_DAILY_TOKENS: int = Field(default=50_000, ge=1_000, le=10_000_000)
    ASSISTANT_GLOBAL_DAILY_TOKENS: int = Field(default=1_000_000, ge=10_000, le=1_000_000_000)
    ASSISTANT_RATE_LIMIT: str = Field(default="10/minute", max_length=64)
    # Classificador local de injeção (Llama Prompt Guard 2, ONNX; docs/assistente.md). Obrigatório em
    # produção com o assistente ligado. Probabilidade de "malicioso" a partir da qual a pergunta é barrada.
    ASSISTANT_PROMPT_GUARD_ENABLED: bool = False
    ASSISTANT_PROMPT_GUARD_THRESHOLD: float = Field(default=0.5, ge=0.05, le=0.99)

    # rooms/ (videochamada com convite; docs/architecture.md). Sem LIVEKIT_URL, as rotas respondem 503.
    LIVEKIT_URL: str | None = Field(default=None, max_length=200)
    LIVEKIT_API_KEY: str = Field(default="", max_length=128)
    LIVEKIT_API_SECRET: SecretStr = SecretStr("")
    CALL_TTL_MINUTES: int = Field(default=120, ge=10, le=480)
    CALL_INVITE_TTL_MINUTES: int = Field(default=15, ge=1, le=60)
    LIVEKIT_TOKEN_TTL_SECONDS: int = Field(default=600, ge=60, le=3600)
    ROOMS_RATE_LIMIT: str = Field(default="30/minute", max_length=64)
    ROOMS_ACCEPT_RATE_LIMIT: str = Field(default="10/minute", max_length=64)
    LIVEKIT_WEBHOOK_RATE_LIMIT: str = Field(default="300/minute", max_length=64)
    WHISPER_MODEL_DIR: Path = BACKEND_DIR / "models" / "whisper-large-v3-turbo"
    VLIBRAS_MODEL_DIR: Path = BACKEND_DIR / "models" / "vlibras-v1.3.4"
    SIGNS_MODEL_DIR: Path = BACKEND_DIR / "models" / "signs"
    PIPER_MODEL_DIR: Path = BACKEND_DIR / "models" / "piper-pt_BR-faber-medium"
    # Modelos do MediaPipe (.task) servidos ao navegador junto com o build (src/web/frontend.py)
    MEDIAPIPE_MODEL_DIR: Path = BACKEND_DIR / "models" / "mediapipe"
    PROMPT_GUARD_MODEL_DIR: Path = BACKEND_DIR / "models" / "prompt-guard-2-86m"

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

    @field_validator("LLM_PROVIDER", "LLM_REASONING_EFFORT", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        # No .env, "LLM_PROVIDER=" (vazio) quer dizer "desligado".
        return None if value == "" else value

    @field_validator("TRANSCRIPTION_PROVIDER", mode="before")
    @classmethod
    def _empty_provider_is_local(cls, value: object) -> object:
        # "TRANSCRIPTION_PROVIDER=" (vazio, como no .env.example) quer dizer o padrão: local.
        return "local" if value == "" else value

    @field_validator("LIVEKIT_URL", mode="before")
    @classmethod
    def _empty_livekit_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("LIVEKIT_URL")
    @classmethod
    def _check_livekit_url(cls, value: str | None) -> str | None:
        # Só a origem do servidor: ws(s)://host[:porta]. Vai para o CSP do app (connect-src).
        if value is None:
            return None
        scheme, sep, rest = value.partition("://")
        if scheme not in ("ws", "wss") or not sep or not rest:
            raise ValueError("use wss://host[:porta]")
        if any(char in rest for char in "/?#@*\\ \"'<>;,") or rest.endswith(":"):
            raise ValueError("só a origem: wss://host[:porta], sem caminho nem '/' no final")
        return value

    @property
    def livekit_enabled(self) -> bool:
        return self.LIVEKIT_URL is not None

    @property
    def livekit_http_origin(self) -> str | None:
        """A mesma origem em http(s): o livekit-client também a consulta por fetch."""
        if self.LIVEKIT_URL is None:
            return None
        return "https" + self.LIVEKIT_URL[3:] if self.LIVEKIT_URL.startswith("wss") else "http" + self.LIVEKIT_URL[2:]

    @field_validator("LLM_MODEL")
    @classmethod
    def _check_llm_model(cls, value: str) -> str:
        # Nome de modelo: letras, dígitos e . - _ : / (ex.: gpt-4.1-mini). Nada que monte URL ou header.
        allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_:/")
        if any(char not in allowed for char in value):
            raise ValueError("use só letras, dígitos e . - _ : /")
        return value

    @field_validator("FRONTEND_DIST_DIR", mode="before")
    @classmethod
    def _empty_dist_is_none(cls, value: object) -> object:
        # "FRONTEND_DIST_DIR=" vazio (como no .env.example) é "não configurado", nunca o caminho ".".
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("PLAYER_ORIGIN")
    @classmethod
    def _check_player_origin(cls, value: str | None) -> str | None:
        return None if value in (None, "") else check_origin(value)

    @field_validator("FORWARDED_ALLOW_IPS", mode="before")
    @classmethod
    def _split_ips(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("FORWARDED_ALLOW_IPS")
    @classmethod
    def _check_ips(cls, ips: list[str]) -> list[str]:
        for ip in ips:
            if ip == "*":
                raise ValueError("'*' não é permitido: liste só os IPs dos proxies")
            ipaddress.ip_network(ip, strict=False)  # ValueError se não for IP ou rede
        return ips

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
        "AUTH_MFA_RATE_LIMIT",
        "AUTH_EXPORT_RATE_LIMIT",
        "SPEECH_RATE_LIMIT",
        "GLOSS_RATE_LIMIT",
        "TRANSLATION_RATE_LIMIT",
        "ASSISTANT_RATE_LIMIT",
        "TTS_RATE_LIMIT",
        "SIGNS_RATE_LIMIT",
        "SIGNS_HOURLY_LIMIT",
        "SIGNS_WEIGHTS_RATE_LIMIT",
        "SIGNS_VOCAB_RATE_LIMIT",
        "SIGNS_LIVE_RATE_LIMIT",
        "ROOMS_RATE_LIMIT",
        "ROOMS_ACCEPT_RATE_LIMIT",
        "LIVEKIT_WEBHOOK_RATE_LIMIT",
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


def _llm_problems(settings: Settings) -> list[str]:
    """Só com o LLM ligado. As mensagens citam nomes de variáveis, nunca a chave."""
    if settings.LLM_PROVIDER is None:
        return []
    problems = []
    key = settings.LLM_API_KEY.get_secret_value()
    if len(key) < 20 or any(char.isspace() for char in key):
        problems.append("LLM_API_KEY: obrigatória com LLM_PROVIDER definido (e sem espaços)")
    if not settings.LLM_MODEL:
        problems.append("LLM_MODEL: obrigatório com LLM_PROVIDER definido")
    return problems


def _assistant_problems(settings: Settings) -> list[str]:
    """Só com o assistente ligado: ele usa o provedor e a chave do LLM."""
    if not settings.ASSISTANT_ENABLED:
        return []
    problems = []
    if settings.LLM_PROVIDER is None:
        problems.append("ASSISTANT_ENABLED=true exige LLM_PROVIDER e LLM_API_KEY")
    if not settings.ASSISTANT_MODEL:
        problems.append("ASSISTANT_MODEL: obrigatório com ASSISTANT_ENABLED=true")
    if settings.is_production and not settings.ASSISTANT_PROMPT_GUARD_ENABLED:
        problems.append("ASSISTANT_PROMPT_GUARD_ENABLED: em produção, obrigatório com o assistente ligado")
    return problems


def _transcription_problems(settings: Settings) -> list[str]:
    """Só no modo groq. A mensagem nunca tem a chave."""
    if settings.TRANSCRIPTION_PROVIDER != "groq":
        return []
    key = settings.GROQ_API_KEY.get_secret_value()
    if len(key) < 20 or any(char.isspace() for char in key):
        return ["GROQ_API_KEY: obrigatória com TRANSCRIPTION_PROVIDER=groq (e sem espaços)"]
    return []


def _livekit_problems(settings: Settings) -> list[str]:
    """Só com a chamada ligada (LIVEKIT_URL definido). As mensagens nunca têm a chave nem o segredo."""
    if not settings.livekit_enabled:
        return []
    problems = []
    key = settings.LIVEKIT_API_KEY
    if not key or any(char.isspace() for char in key):
        problems.append("LIVEKIT_API_KEY: obrigatória com LIVEKIT_URL definido (e sem espaços)")
    secret = settings.LIVEKIT_API_SECRET.get_secret_value()
    if len(secret) < MIN_SECRET_LENGTH or any(char.isspace() for char in secret):
        problems.append(f"LIVEKIT_API_SECRET: obrigatório com LIVEKIT_URL definido, com {MIN_SECRET_LENGTH}+ caracteres")
    if settings.is_production and not (settings.LIVEKIT_URL or "").startswith("wss://"):
        problems.append("LIVEKIT_URL: em produção, precisa ser wss://")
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

    if settings.FRONTEND_DIST_DIR is not None and settings.PLAYER_ORIGIN is None:
        problems.append("FRONTEND_DIST_DIR exige PLAYER_ORIGIN (origem do servidor do player)")

    if settings.GLOSS_DEFAULT_MODE == "neural" and not settings.VLIBRAS_NEURAL_ENABLED:
        problems.append("GLOSS_DEFAULT_MODE=neural exige VLIBRAS_NEURAL_ENABLED=true (modelo neural carregado)")

    problems.extend(_llm_problems(settings))
    problems.extend(_assistant_problems(settings))
    problems.extend(_livekit_problems(settings))
    problems.extend(_transcription_problems(settings))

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
