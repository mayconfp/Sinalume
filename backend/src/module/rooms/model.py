"""Modelos do rooms/ (videochamada com convite). RLS, grants e funções ficam na migração."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import BaseModel, varchar_enum


class CallRole(str, enum.Enum):
    HOST = "host"
    GUEST = "guest"


class Call(BaseModel):
    """Uma chamada. O nome da sala no LiveKit é aleatório e gerado no servidor."""

    __tablename__ = "calls"
    __table_args__ = (Index("ix_calls_host_user_id", "host_user_id"),)

    host_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    livekit_room: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)


class CallParticipant(BaseModel):
    __tablename__ = "call_participants"
    __table_args__ = (
        UniqueConstraint("call_id", "user_id"),
        Index("ix_call_participants_user_id", "user_id"),
    )

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[CallRole] = mapped_column(varchar_enum(CallRole, name="call_role"), nullable=False)
    # Identidade no LiveKit: aleatória, nunca o UUID nem o e-mail da pessoa.
    livekit_identity: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    joined_at: Mapped[datetime | None] = mapped_column(nullable=True)
    left_at: Mapped[datetime | None] = mapped_column(nullable=True)


class CallInvite(BaseModel):
    __tablename__ = "call_invites"
    __table_args__ = (
        CheckConstraint("octet_length(token_hmac) = 32", name="token_hmac_len"),
        Index("ix_call_invites_call_id", "call_id"),
    )

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    # Sem SELECT para a API (grant por coluna): só gravado no INSERT. O aceite é pela função.
    token_hmac: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True, deferred=True, deferred_raiseload=True
    )
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(nullable=True)
    used_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(nullable=True)
