"""Gera o .env do CI com valores de teste aleatórios (nenhum segredo real, nada fixo no repositório).

Roda no runner, antes do `docker compose up`. Cada senha é mascarada no log (`::add-mask::`).
As imagens vêm do `env` do workflow (mesmas tags e digests do .env de desenvolvimento).
"""

import base64
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    passwords = {
        "POSTGRES_PASSWORD": secrets.token_hex(32),
        "POSTGRES_MIGRATION_PASSWORD": secrets.token_hex(32),
        "POSTGRES_APP_PASSWORD": secrets.token_hex(32),
        "REDIS_PASSWORD": secrets.token_hex(32),
    }
    # Segredos da API (o job de segurança sobe a API de verdade). Fernet: 32 bytes em base64 urlsafe.
    api_secrets = {
        "JWT_SECRET_KEY": secrets.token_urlsafe(48),
        "CSRF_SECRET_KEY": secrets.token_urlsafe(48),
        "HMAC_SECRET_KEY": secrets.token_urlsafe(48),
        "FERNET_KEYS": base64.urlsafe_b64encode(os.urandom(32)).decode(),
    }
    for value in [*passwords.values(), *api_secrets.values()]:
        print(f"::add-mask::{value}")

    owner, app, redis = (
        passwords["POSTGRES_MIGRATION_PASSWORD"],
        passwords["POSTGRES_APP_PASSWORD"],
        passwords["REDIS_PASSWORD"],
    )
    db = "postgresql+asyncpg://{user}:{password}@127.0.0.1:5432/{name}"
    values = {
        "ENVIRONMENT": "development",
        "POSTGRES_IMAGE": os.environ["CI_POSTGRES_IMAGE"],
        "REDIS_IMAGE": os.environ["CI_REDIS_IMAGE"],
        "MAILPIT_IMAGE": os.environ["CI_MAILPIT_IMAGE"],
        "POSTGRES_BIND_HOST": "127.0.0.1",
        "POSTGRES_PORT": "5432",
        "REDIS_BIND_HOST": "127.0.0.1",
        "REDIS_PORT": "6379",
        "MAILPIT_BIND_HOST": "127.0.0.1",
        "MAILPIT_SMTP_PORT": "1025",
        "MAILPIT_UI_PORT": "8025",
        **passwords,
        **api_secrets,
        # Mesmo cálculo do .env de dev: API_WORKERS x (DB_POOL_SIZE + DB_MAX_OVERFLOW) + margem.
        "API_WORKERS": "1",
        "DB_POOL_SIZE": "5",
        "DB_MAX_OVERFLOW": "5",
        "POSTGRES_APP_CONNECTION_LIMIT": "12",
        "DATABASE_URL": db.format(user="sinalume_app", password=app, name="sinalume"),
        "DATABASE_MIGRATION_URL": db.format(user="sinalume_owner", password=owner, name="sinalume"),
        "DATABASE_TEST_URL": db.format(user="sinalume_app", password=app, name="sinalume_test"),
        "DATABASE_TEST_MIGRATION_URL": db.format(user="sinalume_owner", password=owner, name="sinalume_test"),
        "REDIS_URL": f"redis://:{redis}@127.0.0.1:6379/0",
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": "1025",
        "SMTP_FROM": "no-reply@sinalume.local",
    }
    env_file = ROOT / ".env"
    env_file.write_text("".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")
    env_file.chmod(0o600)
    print(f".env do CI gerado com {len(values)} variáveis")


if __name__ == "__main__":
    main()
