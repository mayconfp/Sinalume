"""Ambiente de teste: variáveis definidas antes de importar o app.

Segredos gerados na hora (nunca fixos no código). Sem modelos: ML_PRELOAD=false.
- ENVIRONMENT=test (padrão): rate limit em memory://, sem Redis.
- ENVIRONMENT=development: rate limit no Redis local; o REDIS_URL vem do .env da raiz
  (suba antes com `docker compose up -d redis`).
- Banco: sinalume_test (DATABASE_TEST_URL / DATABASE_TEST_MIGRATION_URL do .env). A migração é
  aplicada no início da sessão; cada teste de banco começa com as tabelas vazias (TRUNCATE como dono,
  porque os services abrem as próprias transações e os testes de concorrência precisam de commits).
  Sem o Postgres no ar, esses testes são pulados com o motivo.
"""

import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path

from sqlalchemy.engine import make_url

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

# Banco de teste (sinalume_test). Sem ele no .env, os testes de banco são pulados.
_DOTENV = read_dotenv(PROJECT_ROOT / ".env")
TEST_DATABASE_URL = _DOTENV.get("DATABASE_TEST_URL", "")
TEST_DATABASE_MIGRATION_URL = _DOTENV.get("DATABASE_TEST_MIGRATION_URL", "")
HAS_TEST_DATABASE = bool(TEST_DATABASE_URL and TEST_DATABASE_MIGRATION_URL)


def _database_reachable() -> bool:
    if not HAS_TEST_DATABASE:
        return False
    url = make_url(TEST_DATABASE_URL)
    try:
        with socket.create_connection((url.host or "127.0.0.1", url.port or 5432), timeout=1):
            return True
    except OSError:
        return False


DATABASE_AVAILABLE = _database_reachable()
DATABASE_SKIP_REASON = (
    "Postgres de teste indisponível: defina DATABASE_TEST_URL/DATABASE_TEST_MIGRATION_URL no .env "
    "e suba com `docker compose up -d postgres`"
)

os.environ.update(
    {
        "ENVIRONMENT": TEST_ENVIRONMENT,
        "CORS_ALLOWED_ORIGINS": TEST_ORIGIN,
        "REDIS_URL": TEST_REDIS_URL,
        "DATABASE_URL": TEST_DATABASE_URL or "postgresql+asyncpg://sinalume_app:x@127.0.0.1:1/indisponivel",
        "DATABASE_MIGRATION_URL": TEST_DATABASE_MIGRATION_URL
        or "postgresql+asyncpg://sinalume_owner:x@127.0.0.1:1/indisponivel",
        "DB_POOL_SIZE": "3",
        "DB_MAX_OVERFLOW": "2",
        "APP_PUBLIC_URL": TEST_ORIGIN,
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


# --- Banco e auth ---------------------------------------------------------------------------------

BACKEND_DIR = PROJECT_ROOT / "backend"
AUTH_TABLES = "public.audit_events, public.auth_one_time_tokens, public.auth_sessions, public.users"
STRONG_PASSWORD = "cavalo-correto-bateria-grampo"
requires_db = pytest.mark.skipif(not DATABASE_AVAILABLE, reason=DATABASE_SKIP_REASON)


@pytest.fixture(scope="session")
def migrated_database() -> None:
    """`alembic upgrade head` no sinalume_test, num processo à parte (o env.py usa asyncio.run)."""
    if not DATABASE_AVAILABLE:
        pytest.skip(DATABASE_SKIP_REASON)
    env = {
        **os.environ,
        "DATABASE_MIGRATION_URL": TEST_DATABASE_MIGRATION_URL,
        "DATABASE_URL": TEST_DATABASE_URL,
        "PYTHONIOENCODING": "utf-8",
    }
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR, env=env, capture_output=True, encoding="utf-8", timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]


@pytest.fixture
async def owner_engine(migrated_database):
    from sqlalchemy import pool
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(TEST_DATABASE_MIGRATION_URL, poolclass=pool.NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def app_engine(migrated_database):
    """Conexão direta como sinalume_app (o usuário da API), para os testes de RLS e grants."""
    from sqlalchemy import pool
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(TEST_DATABASE_URL, poolclass=pool.NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def clean_db(owner_engine) -> None:
    from sqlalchemy import text

    async with owner_engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {AUTH_TABLES} CASCADE"))


def auth_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "RATE_LIMIT_DEFAULT": "1000/minute",
        "AUTH_LOGIN_RATE_LIMIT": "1000/minute",
        "AUTH_REGISTER_RATE_LIMIT": "1000/minute",
        "AUTH_FORGOT_RATE_LIMIT": "1000/minute",
        "AUTH_REFRESH_RATE_LIMIT": "1000/minute",
        "AUTH_MFA_RATE_LIMIT": "1000/minute",
        "AUTH_EXPORT_RATE_LIMIT": "1000/minute",
        # O mínimo aceito, para a suíte não esperar 400 ms a cada cadastro; os testes de tempo sobem.
        "AUTH_MIN_RESPONSE_MS": 100,
    }
    values.update(overrides)
    return make_settings(**values)


@pytest.fixture
def auth_settings_overrides() -> dict[str, object]:
    """Sobrescreva no teste (ou num módulo) para mudar a config do auth_app."""
    return {}


@pytest.fixture
async def auth_app(clean_db, auth_settings_overrides):
    from src.util.email import MemoryEmailSender

    application = create_app(
        auth_settings(**auth_settings_overrides),
        rate_limiter=RateLimiter("async+memory://", "1000/minute"),
        email_sender=MemoryEmailSender(),
    )
    await application.state.kv.reset()
    async with application.router.lifespan_context(application):
        yield application


def make_client(application: FastAPI, ip: str = "127.0.0.1") -> httpx.AsyncClient:
    # https: os cookies Secure só voltam em https. Origin da lista do CORS (CSRF de login).
    transport = httpx.ASGITransport(app=application, raise_app_exceptions=False, client=(ip, 50000))
    return httpx.AsyncClient(transport=transport, base_url="https://testserver", headers={"Origin": TEST_ORIGIN})


@pytest.fixture
async def auth_client(auth_app):
    async with make_client(auth_app) as http:
        yield http
