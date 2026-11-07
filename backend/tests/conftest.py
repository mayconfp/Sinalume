"""Ambiente de teste: variáveis definidas antes de importar o app.

Segredos gerados na hora (nunca fixos no código). Sem modelos: ML_PRELOAD=false.
- ENVIRONMENT=test (padrão): rate limit em memory://, sem Redis.
- ENVIRONMENT=development: rate limit no Redis local; o REDIS_URL vem do .env da raiz
  (suba antes com `docker compose up -d redis`).
"""

import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet

TEST_ORIGIN = "http://localhost:5173"
RATE_LIMIT_PER_MINUTE = 30
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def read_dotenv(path: Path) -> dict[str, str]:
    """Leitura simples de KEY=VALUE, sem expandir variáveis."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


TEST_ENVIRONMENT = os.environ.get("ENVIRONMENT", "test")
if TEST_ENVIRONMENT not in ("test", "development"):
    raise RuntimeError("Os testes só rodam com ENVIRONMENT=test ou development")

if TEST_ENVIRONMENT == "development":
    TEST_REDIS_URL = read_dotenv(PROJECT_ROOT / ".env").get("REDIS_URL", "")
    if not TEST_REDIS_URL:
        raise RuntimeError("ENVIRONMENT=development precisa de REDIS_URL no .env da raiz")
else:
    TEST_REDIS_URL = "redis://localhost:6379/0"  # não usado: test vai para memory://

os.environ.update(
    {
        "ENVIRONMENT": TEST_ENVIRONMENT,
        "CORS_ALLOWED_ORIGINS": TEST_ORIGIN,
        "REDIS_URL": TEST_REDIS_URL,
        "JWT_SECRET_KEY": secrets.token_urlsafe(48),
        "CSRF_SECRET_KEY": secrets.token_urlsafe(48),
        "HMAC_SECRET_KEY": secrets.token_urlsafe(48),
        "FERNET_KEYS": Fernet.generate_key().decode(),
        "MAX_BODY_BYTES": "4096",
        "RATE_LIMIT_DEFAULT": f"{RATE_LIMIT_PER_MINUTE}/minute",
        "ML_PRELOAD": "false",
        "VLIBRAS_NEURAL_ENABLED": "false",
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from pydantic import BaseModel, ConfigDict, Field  # noqa: E402

from src.core.config import Settings, get_settings  # noqa: E402
from src.core.rate_limit import RateLimiter  # noqa: E402
from src.main import create_app  # noqa: E402


class ItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nome: str = Field(min_length=1, max_length=50)
    quantidade: int = Field(ge=1, le=100)


def add_test_routes(app: FastAPI) -> None:
    """Rotas só dos testes, para exercitar corpo, validação e erro interno."""

    @app.post("/_test/body")
    async def read_body(payload: dict) -> dict[str, int]:
        return {"keys": len(payload)}

    @app.post("/_test/items")
    async def create_item(item: ItemIn) -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/_test/search")
    async def search(q: str = "") -> dict[str, int]:
        return {"length": len(q)}

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("dado-pessoal-que-nao-pode-vazar")


def make_settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def memory_limiter() -> RateLimiter:
    """Para apps de teste com ENVIRONMENT=production/development, que apontariam para o Redis."""
    return RateLimiter("async+memory://", f"{RATE_LIMIT_PER_MINUTE}/minute")


@pytest.fixture(autouse=True)
async def _reset_rate_limit() -> None:
    """Cada app de teste tem o próprio limitador; no Redis (development) os contadores
    persistem entre apps, então o storage é limpo antes de cada teste."""
    settings = get_settings()
    await RateLimiter(settings.rate_limit_storage_uri, settings.RATE_LIMIT_DEFAULT).reset()


@pytest.fixture
def app() -> FastAPI:
    application = create_app(make_settings())
    add_test_routes(application)
    return application


@pytest.fixture
async def client(app: FastAPI):
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http
