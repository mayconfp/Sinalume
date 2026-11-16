"""Único caminho para promover alguém a REVIEWER (ou voltar a USER). Não concede nem retira ADMIN.

Uso:  uv run python -m scripts.set_role --role REVIEWER [--user-id <uuid>]
      (sem --user-id, o e-mail é pedido no terminal, fora do histórico do shell)

- Conecta como dono (sinalume_owner); lê só DATABASE_MIGRATION_URL e HMAC_SECRET_KEY.
- Pede confirmação: digitar o papel de novo.
- Revoga as sessões do usuário (o papel vai no JWT; os access tokens já emitidos valem até
  ACCESS_TOKEN_TTL_MINUTES, porque o script não toca no Redis da denylist).
- Audita `role_changed:<antigo>-><novo>` só com o user_id.
"""

import argparse
import sys
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from scripts._owner_db import DEFAULT_ENV_FILE, ScriptError, assert_is_owner, owner_engine, read_config, require, run
from src.module.auth.model import AuditEvent, AuthSession, RevokeReason, User, UserRole
from src.module.auth.schemas import parse_email
from src.util.crypto import hmac_sha256

CONFIG_NAMES = ("DATABASE_MIGRATION_URL", "HMAC_SECRET_KEY")
ASSIGNABLE = {UserRole.USER.value, UserRole.REVIEWER.value}


async def set_role(
    config: Mapping[str, str],
    new_role: str,
    confirm: Callable[[str], str],
    user_id: uuid.UUID | None = None,
    email: str | None = None,
) -> str:
    require(config, *CONFIG_NAMES)
    if new_role not in ASSIGNABLE:
        raise ScriptError("papel não permitido: só USER ou REVIEWER (ADMIN só pelo seed_admin)")
    if (user_id is None) == (email is None):
        raise ScriptError("informe o usuário por --user-id ou pelo e-mail no terminal")
    if confirm(f"Digite {new_role} para confirmar: ").strip() != new_role:
        raise ScriptError("confirmação não conferiu; nada foi feito")

    if email is not None:
        try:
            normalized = parse_email(email)
        except ValueError:
            raise ScriptError("e-mail inválido") from None
        condition = User.email_hmac == hmac_sha256(config["HMAC_SECRET_KEY"], "email:" + normalized)
    else:
        condition = User.id == user_id

    engine = owner_engine(config["DATABASE_MIGRATION_URL"])
    try:
        await assert_is_owner(engine)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session, session.begin():
            row = (
                await session.execute(
                    select(User.id, User.role).where(condition, User.deleted_at.is_(None)).with_for_update()
                )
            ).first()
            if row is None:
                raise ScriptError("usuário não encontrado")
            if row.role == UserRole.ADMIN:
                raise ScriptError("o papel de um ADMIN não é alterado por este script")
            if row.role.value == new_role:
                return "unchanged"
            now = datetime.now(UTC)
            await session.execute(
                update(User)
                .where(User.id == row.id)
                .values(role=UserRole(new_role), updated_at=now)
                .execution_options(synchronize_session=False)
            )
            await session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == row.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now, revoke_reason=RevokeReason.ROLE_CHANGED, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            session.add(AuditEvent(user_id=row.id, action=f"role_changed:{row.role.value}->{new_role}"))
            return "changed"
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None, env_file: Path | None = DEFAULT_ENV_FILE, ask=input) -> int:
    parser = argparse.ArgumentParser(prog="set_role", description="Promove a REVIEWER ou volta a USER.")
    parser.add_argument("--role", required=True, choices=sorted(ASSIGNABLE))
    parser.add_argument("--user-id", type=uuid.UUID)
    args = parser.parse_args(argv)
    config = read_config(CONFIG_NAMES, env_file)
    email = None if args.user_id else ask("E-mail do usuário: ")
    try:
        outcome = run(set_role(config, args.role, ask, user_id=args.user_id, email=email))
    except ScriptError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    print("Papel alterado; sessões revogadas." if outcome == "changed" else "O usuário já tem esse papel.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
