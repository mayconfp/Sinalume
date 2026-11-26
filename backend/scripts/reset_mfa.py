"""Remove o MFA de uma conta que perdeu o celular e os códigos de recuperação. Sem rota HTTP.

Uso:  uv run python -m scripts.reset_mfa [--user-id <uuid>]
      (sem --user-id, o e-mail é pedido no terminal, fora do histórico do shell)

- Conecta como dono (sinalume_owner). Lê só o banco, as chaves de HMAC e Fernet (para achar a conta
  e decifrar o e-mail do aviso) e o SMTP.
- Pede confirmação: digitar RESETAR.
- Apaga o segredo e os códigos de recuperação, revoga todas as sessões (`mfa_changed`) e audita
  `mfa_reset_by_admin` só com o user_id. Os access tokens já emitidos valem até
  ACCESS_TOKEN_TTL_MINUTES, como no set_role (o script não toca no Redis da denylist).
- Manda à conta um e-mail de aviso, sem código nem segredo.

Antes de rodar, confirme a identidade da pessoa por um canal que não seja só o e-mail da conta.
"""

import argparse
import sys
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from scripts._owner_db import DEFAULT_ENV_FILE, ScriptError, assert_is_owner, owner_engine, read_config, require, run
from src.module.auth.model import AuditEvent, AuthMfa, AuthSession, MfaRecoveryCode, RevokeReason, User
from src.module.auth.schemas import parse_email
from src.module.auth.service import mfa_changed_email
from src.util.crypto import Crypto
from src.util.email import EmailSender, SmtpEmailSender, send_safely

CONFIG_NAMES = (
    "DATABASE_MIGRATION_URL",
    "HMAC_SECRET_KEY",
    "FERNET_KEYS",
    "APP_PUBLIC_URL",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_USER",
    "SMTP_PASSWORD",
    "SMTP_FROM",
    "SMTP_STARTTLS",
)
REQUIRED = ("DATABASE_MIGRATION_URL", "HMAC_SECRET_KEY", "FERNET_KEYS", "APP_PUBLIC_URL")
CONFIRMATION = "RESETAR"


async def reset_mfa(
    config: Mapping[str, str],
    confirm: Callable[[str], str],
    sender: EmailSender,
    user_id: uuid.UUID | None = None,
    email: str | None = None,
) -> str:
    require(config, *REQUIRED)
    if (user_id is None) == (email is None):
        raise ScriptError("informe o usuário por --user-id ou pelo e-mail no terminal")
    if confirm(f"Digite {CONFIRMATION} para confirmar: ").strip() != CONFIRMATION:
        raise ScriptError("confirmação não conferiu; nada foi feito")

    crypto = Crypto(config["HMAC_SECRET_KEY"], config["FERNET_KEYS"])
    if email is not None:
        try:
            normalized = parse_email(email)
        except ValueError:
            raise ScriptError("e-mail inválido") from None
        condition = User.email_hmac == crypto.email_hmac(normalized)
    else:
        condition = User.id == user_id

    engine = owner_engine(config["DATABASE_MIGRATION_URL"])
    try:
        await assert_is_owner(engine)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session, session.begin():
            row = (
                await session.execute(
                    select(User.id, User.email_encrypted).where(condition, User.deleted_at.is_(None)).with_for_update()
                )
            ).first()
            if row is None:
                raise ScriptError("usuário não encontrado")
            removed = (
                await session.execute(
                    delete(AuthMfa).where(AuthMfa.user_id == row.id).execution_options(synchronize_session=False)
                )
            ).rowcount
            if not removed:
                return "unchanged"
            await session.execute(
                delete(MfaRecoveryCode)
                .where(MfaRecoveryCode.user_id == row.id)
                .execution_options(synchronize_session=False)
            )
            now = datetime.now(UTC)
            await session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == row.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now, revoke_reason=RevokeReason.MFA_CHANGED, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            session.add(AuditEvent(user_id=row.id, action="mfa_reset_by_admin"))
            to = crypto.decrypt(row.email_encrypted)
    finally:
        await engine.dispose()
    await send_safely(sender, mfa_changed_email(to, "reset", config["APP_PUBLIC_URL"]))
    return "reset"


def smtp_sender(config: Mapping[str, str]) -> SmtpEmailSender:
    return SmtpEmailSender(
        host=config.get("SMTP_HOST") or "127.0.0.1",
        port=int(config.get("SMTP_PORT") or 1025),
        sender=config.get("SMTP_FROM") or "no-reply@sinalume.local",
        user=config.get("SMTP_USER") or "",
        password=config.get("SMTP_PASSWORD") or "",
        starttls=(config.get("SMTP_STARTTLS") or "").lower() in ("1", "true", "yes"),
        timeout=10,
    )


def main(argv: list[str] | None = None, env_file: Path | None = DEFAULT_ENV_FILE, ask=input) -> int:
    parser = argparse.ArgumentParser(prog="reset_mfa", description="Remove o MFA de uma conta.")
    parser.add_argument("--user-id", type=uuid.UUID)
    args = parser.parse_args(argv)
    config = read_config(CONFIG_NAMES, env_file)
    email = None if args.user_id else ask("E-mail do usuário: ")
    try:
        outcome = run(reset_mfa(config, ask, smtp_sender(config), user_id=args.user_id, email=email))
    except ScriptError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    print("MFA removido; sessões revogadas e aviso enviado." if outcome == "reset" else "A conta não tinha MFA.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
