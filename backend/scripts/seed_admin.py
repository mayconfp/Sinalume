"""Cria a conta ADMIN (única forma de existir um ADMIN; nenhuma rota HTTP faz isso).

Uso:  uv run python -m scripts.seed_admin [--rotate-password]

- Lê SÓ ADMIN_EMAIL, ADMIN_PASSWORD_HASH, DATABASE_MIGRATION_URL, HMAC_SECRET_KEY e FERNET_KEYS,
  do ambiente ou do .env (sem instanciar o Settings). As duas chaves gravam o e-mail igual à API.
- ADMIN_PASSWORD_HASH precisa ser um `$argon2id$` com m ≥ 19456 KiB, t ≥ 2 e p ≥ 1 (mínimo da OWASP).
  Texto puro, argon2i, bcrypt e parâmetros fracos são recusados. Gere com scripts/hash_password.py.
- Conecta como dono (sinalume_owner). Idempotente: se o admin existe, não faz nada (código 0).
  `--rotate-password` troca o hash, revoga as sessões do admin e audita.
- Auditoria só com o user_id. Nenhuma mensagem com e-mail ou hash.
- Em produção, as ADMIN_* chegam por Docker secret só para este job, nunca ao container da API.
- O ADMIN ainda não é usado por nenhuma rota (só depois do MFA).
"""

import argparse
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import argon2
from argon2.exceptions import InvalidHashError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from scripts._owner_db import (
    DEFAULT_ENV_FILE,
    ScriptError,
    assert_is_owner,
    owner_engine,
    read_config,
    require,
    run,
)
from src.module.auth.model import AuditEvent, AuthSession, RevokeReason, User, UserRole, UserStatus
from src.module.auth.schemas import parse_email
from src.util.crypto import Crypto

CONFIG_NAMES = ("ADMIN_EMAIL", "ADMIN_PASSWORD_HASH", "DATABASE_MIGRATION_URL", "HMAC_SECRET_KEY", "FERNET_KEYS")
MIN_MEMORY_KIB = 19456
MIN_TIME_COST = 2
MIN_PARALLELISM = 1
MIN_SALT_BYTES = 16
MIN_HASH_BYTES = 32
# Formato PHC do argon2id (v=19), salt e digest em base64 sem padding. Regex ancorada e linear,
# aplicada a um valor do operador (não a entrada de usuário).
PHC_ARGON2ID = re.compile(r"\$argon2id\$v=19\$m=\d{1,10},t=\d{1,10},p=\d{1,3}\$[A-Za-z0-9+/]{22,}\$[A-Za-z0-9+/]{43,}")
SEED_TERMS_VERSION = "admin-seed"


def admin_hash_problem(value: str) -> str | None:
    if not value.startswith("$argon2id$"):
        return "ADMIN_PASSWORD_HASH precisa ser um hash $argon2id$ (gere com scripts/hash_password.py)"
    if not PHC_ARGON2ID.fullmatch(value):
        return "ADMIN_PASSWORD_HASH não é um hash Argon2 válido"
    try:
        params = argon2.extract_parameters(value)
    except (InvalidHashError, ValueError):
        return "ADMIN_PASSWORD_HASH não é um hash Argon2 válido"
    if params.salt_len < MIN_SALT_BYTES or params.hash_len < MIN_HASH_BYTES:
        return "ADMIN_PASSWORD_HASH com salt ou hash curto demais"
    if params.type is not argon2.Type.ID:
        return "ADMIN_PASSWORD_HASH precisa ser argon2id"
    if (
        params.memory_cost < MIN_MEMORY_KIB
        or params.time_cost < MIN_TIME_COST
        or params.parallelism < MIN_PARALLELISM
    ):
        return f"ADMIN_PASSWORD_HASH com parâmetros abaixo do mínimo (m≥{MIN_MEMORY_KIB}, t≥{MIN_TIME_COST}, p≥1)"
    return None


async def seed_admin(config: Mapping[str, str], rotate_password: bool = False) -> str:
    """Devolve o que foi feito: "created", "unchanged" ou "rotated". Erros: ScriptError."""
    require(config, *CONFIG_NAMES)
    problem = admin_hash_problem(config["ADMIN_PASSWORD_HASH"])
    if problem:
        raise ScriptError(problem)
    try:
        email = parse_email(config["ADMIN_EMAIL"])
    except ValueError:
        raise ScriptError("ADMIN_EMAIL inválido") from None

    crypto = Crypto(config["HMAC_SECRET_KEY"], config["FERNET_KEYS"])
    email_hmac = crypto.email_hmac(email)
    engine = owner_engine(config["DATABASE_MIGRATION_URL"])
    try:
        await assert_is_owner(engine)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session, session.begin():
            existing = (
                await session.execute(select(User.id, User.role).where(User.email_hmac == email_hmac).with_for_update())
            ).first()
            now = datetime.now(UTC)
            if existing is None:
                user = User(
                    email_hmac=email_hmac,
                    email_encrypted=crypto.encrypt(email),
                    password_hash=config["ADMIN_PASSWORD_HASH"],
                    role=UserRole.ADMIN,
                    status=UserStatus.ACTIVE,
                    email_verified_at=now,
                    terms_version=SEED_TERMS_VERSION,
                    terms_accepted_at=now,
                    adult_declared_at=now,
                )
                session.add(user)
                await session.flush()
                session.add(AuditEvent(user_id=user.id, action="admin_seeded"))
                return "created"
            if existing.role != UserRole.ADMIN:
                raise ScriptError("já existe uma conta com esse e-mail que não é ADMIN; nada foi feito")
            if not rotate_password:
                return "unchanged"
            await session.execute(
                update(User)
                .where(User.id == existing.id)
                .values(password_hash=config["ADMIN_PASSWORD_HASH"], updated_at=now)
                .execution_options(synchronize_session=False)
            )
            await session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == existing.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now, revoke_reason=RevokeReason.ADMIN, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            session.add(AuditEvent(user_id=existing.id, action="admin_password_rotated"))
            return "rotated"
    finally:
        await engine.dispose()


MESSAGES = {
    "created": "Admin criado.",
    "unchanged": "Admin já existe; nada foi alterado (use --rotate-password para trocar a senha).",
    "rotated": "Senha do admin trocada; sessões revogadas.",
}


def main(argv: list[str] | None = None, env_file: Path | None = DEFAULT_ENV_FILE) -> int:
    parser = argparse.ArgumentParser(prog="seed_admin", description="Cria a conta ADMIN (idempotente).")
    parser.add_argument("--rotate-password", action="store_true", help="troca o hash do admin existente")
    args = parser.parse_args(argv)
    config = read_config(CONFIG_NAMES, env_file)
    try:
        outcome = run(seed_admin(config, rotate_password=args.rotate_password))
    except ScriptError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    print(MESSAGES[outcome])
    return 0


if __name__ == "__main__":
    sys.exit(main())
