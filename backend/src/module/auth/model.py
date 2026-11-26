"""Modelos do auth/. RLS, grants e funções ficam na migração (alembic/versions)."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, LargeBinary, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, BaseModel, aware_utcnow, varchar_enum


class UserRole(str, enum.Enum):
    USER = "USER"
    REVIEWER = "REVIEWER"
    ADMIN = "ADMIN"


class UserStatus(str, enum.Enum):
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class TokenPurpose(str, enum.Enum):
    RESET_PASSWORD = "RESET_PASSWORD"
    VERIFY_EMAIL = "VERIFY_EMAIL"


class RevokeReason(str, enum.Enum):
    LOGOUT = "logout"
    REUSE_DETECTED = "reuse_detected"
    PASSWORD_CHANGED = "password_changed"
    ACCOUNT_DELETED = "account_deleted"
    ROLE_CHANGED = "role_changed"
    ADMIN = "admin"
    MFA_CHANGED = "mfa_changed"


class User(BaseModel):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("octet_length(email_hmac) = 32", name="email_hmac_len"),)

    # A API não tem SELECT nesta coluna (grant por coluna): deferred + raiseload para o ORM nunca
    # incluí-la num SELECT/RETURNING. A busca por e-mail é só pela função auth_lookup_by_email.
    email_hmac: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True, deferred=True, deferred_raiseload=True
    )
    email_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    # A API não envia `role` no INSERT (nem tem grant na coluna): vale o default do banco.
    role: Mapped[UserRole] = mapped_column(
        varchar_enum(UserRole, name="user_role"), nullable=False, server_default=text("'USER'")
    )
    status: Mapped[UserStatus] = mapped_column(varchar_enum(UserStatus, name="user_status"), nullable=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(nullable=True)
    terms_version: Mapped[str] = mapped_column(String(32), nullable=False)
    terms_accepted_at: Mapped[datetime] = mapped_column(nullable=False)
    adult_declared_at: Mapped[datetime] = mapped_column(nullable=False)


class AuthSession(BaseModel):
    """Um refresh token. A família agrupa as rotações de um mesmo login."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint("octet_length(token_hmac) = 32", name="token_hmac_len"),
        Index("ix_auth_sessions_user_id", "user_id"),
        Index("ix_auth_sessions_family_id", "family_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auth_sessions.id", ondelete="SET NULL"), nullable=True
    )
    # Sem SELECT para a API (ver email_hmac em User): só gravado no INSERT.
    token_hmac: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True, deferred=True, deferred_raiseload=True
    )
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    revoke_reason: Mapped[RevokeReason | None] = mapped_column(
        varchar_enum(RevokeReason, name="revoke_reason"), nullable=True
    )
    device_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Preenchido quando o login passou pelo segundo fator; a rotação do refresh copia para o filho.
    mfa_at: Mapped[datetime | None] = mapped_column(nullable=True)


class OneTimeToken(BaseModel):
    __tablename__ = "auth_one_time_tokens"
    __table_args__ = (
        CheckConstraint("octet_length(token_hmac) = 32", name="token_hmac_len"),
        Index("ix_auth_one_time_tokens_user_purpose", "user_id", "purpose"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    purpose: Mapped[TokenPurpose] = mapped_column(varchar_enum(TokenPurpose, name="token_purpose"), nullable=False)
    # Sem SELECT para a API (ver email_hmac em User): só gravado no INSERT.
    token_hmac: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True, deferred=True, deferred_raiseload=True
    )
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(nullable=True)


class AuthMfa(BaseModel):
    """Segundo fator (TOTP) de um usuário. `enabled_at` nulo: cadastro iniciado, ainda não confirmado."""

    __tablename__ = "auth_mfa"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)  # Fernet (MultiFernet)
    enabled_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # Último passo de 30 s aceito: códigos desse passo ou de passos anteriores são recusados.
    last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class MfaRecoveryCode(BaseModel):
    __tablename__ = "auth_mfa_recovery_codes"
    __table_args__ = (
        CheckConstraint("octet_length(code_hmac) = 32", name="code_hmac_len"),
        Index("ix_auth_mfa_recovery_codes_user_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Sem SELECT para a API: o consumo é só pela função auth_consume_recovery_code.
    code_hmac: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True, deferred=True, deferred_raiseload=True
    )
    used_at: Mapped[datetime | None] = mapped_column(nullable=True)


class AuditEvent(Base):
    """Append-only: sem updated_at/deleted_at. A API só tem INSERT e SELECT dos próprios eventos."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_user_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip_hmac: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=aware_utcnow, nullable=False)
