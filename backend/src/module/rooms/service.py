"""Videochamada com convite (docs/architecture.md).

- Toda leitura passa pelo RLS (`db.user_session`): uma chamada de outra pessoa não aparece, e a
  resposta é a mesma de uma chamada que não existe (anti-IDOR).
- O convite é um token aleatório de 32 bytes, salvo como HMAC-SHA256, de uso único e validade curta.
  O aceite é pela função rooms_accept_invite, que devolve NULL em qualquer recusa: a resposta é sempre
  a mesma, sem dizer o motivo.
- Os logs têm só o tipo do evento e contagens: nunca token, nome da sala, identidade ou usuário.
"""

import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import Settings
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.db.session import DatabaseSessionManager
from src.errors.router import (
    conflict_error,
    forbidden_error,
    not_found_error,
    payload_too_large_error,
    service_unavailable_error,
    unauthorized_error,
    validation_error,
)
from src.module.rooms.livekit import WEBHOOK_EVENTS, LiveKitGateway, WebhookInvalid
from src.module.rooms.model import Call, CallInvite, CallParticipant, CallRole
from src.module.rooms.schemas import AcceptOut, CallOut, InviteOut, TokenOut
from src.util.crypto import Crypto, new_token
from src.util.qr import qr_matrix

logger = logging.getLogger("src.rooms")

DISABLED_DETAIL = "Chamada indisponível"
NOT_FOUND_DETAIL = "Chamada não encontrada"
INVALID_INVITE_DETAIL = "Convite inválido ou vencido"
ENDED_DETAIL = "Chamada encerrada"
HOST_ONLY_DETAIL = "Só quem criou a chamada pode fazer isso"
INVITE_PATH = "/chamada/entrar#convite="
# Os eventos do LiveKit têm poucos KB; o limite geral da API (MAX_BODY_BYTES) é maior.
WEBHOOK_MAX_BYTES = 64 * 1024
WEBHOOK_MAX_AUTH_CHARS = 4096
# Nome que o outro lado vê no LiveKit: o papel, nunca o nome ou o e-mail da pessoa.
DISPLAY_NAMES = {CallRole.HOST: "Anfitrião", CallRole.GUEST: "Convidado"}

ACCEPT_INVITE = text("SELECT public.rooms_accept_invite(:token_hmac, :identity)")
WEBHOOK_EVENT = text("SELECT public.rooms_webhook_event(:room, :identity, :event)")


def _random_name(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(18)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class RoomsService:
    settings: Settings
    db: DatabaseSessionManager
    crypto: Crypto
    livekit: LiveKitGateway | None
    limiter: RateLimiter
    ip: str

    async def _limit(self, user_id: uuid.UUID, limit: str | None = None) -> None:
        await enforce_route_limit(
            self.limiter, limit or self.settings.ROOMS_RATE_LIMIT, [f"rooms:user:{user_id}", f"rooms:ip:{self.ip}"]
        )

    def _gateway(self) -> LiveKitGateway:
        if self.livekit is None:
            raise service_unavailable_error(DISABLED_DETAIL)
        return self.livekit

    # --- Rotas da pessoa logada --------------------------------------------------------------------

    async def create(self, user_id: uuid.UUID) -> CallOut:
        await self._limit(user_id)
        gateway = self._gateway()
        now = _now()
        async with self.db.user_session(user_id) as session:
            # No máximo uma chamada aberta por pessoa: criar outra encerra as anteriores.
            previous = (
                await session.scalars(
                    select(Call).where(Call.host_user_id == user_id, Call.ended_at.is_(None))
                )
            ).all()
            for call in previous:
                call.ended_at = now
                call.updated_at = now
            call = Call(
                host_user_id=user_id,
                livekit_room=_random_name("sl-"),
                expires_at=now + timedelta(minutes=self.settings.CALL_TTL_MINUTES),
            )
            session.add(call)
            await session.flush()
            session.add(
                CallParticipant(
                    call_id=call.id, user_id=user_id, role=CallRole.HOST, livekit_identity=_random_name("p-")
                )
            )
        for old in previous:
            await gateway.delete_room(old.livekit_room)
        logger.info("Chamada criada (%d anteriores encerradas)", len(previous))
        return CallOut(
            id=call.id, role="host", expires_at=call.expires_at, ended=False, has_guest=False, other_present=False
        )

    async def get(self, call_id: uuid.UUID, user_id: uuid.UUID) -> CallOut:
        await self._limit(user_id)
        async with self.db.user_session(user_id) as session:
            call, me, other = await self._load(session, call_id, user_id)
        return self._out(call, me, other)

    async def invite(self, call_id: uuid.UUID, user_id: uuid.UUID) -> InviteOut:
        await self._limit(user_id)
        self._gateway()
        now = _now()
        token = new_token()
        async with self.db.user_session(user_id) as session:
            call, me, other = await self._load(session, call_id, user_id)
            self._require_host(me)
            self._require_open(call)
            if other is not None:
                raise conflict_error("A chamada já tem um convidado")
            # Gerar um convite novo anula o anterior.
            active = (
                await session.scalars(
                    select(CallInvite).where(
                        CallInvite.call_id == call.id, CallInvite.used_at.is_(None), CallInvite.revoked_at.is_(None)
                    )
                )
            ).all()
            for old in active:
                old.revoked_at = now
                old.updated_at = now
            expires_at = min(now + timedelta(minutes=self.settings.CALL_INVITE_TTL_MINUTES), call.expires_at)
            session.add(CallInvite(call_id=call.id, token_hmac=self._invite_hmac(token), expires_at=expires_at))
        logger.info("Convite gerado (%d anulados)", len(active))
        url = self.settings.APP_PUBLIC_URL + INVITE_PATH + token
        return InviteOut(url=url, expires_at=expires_at, qr=qr_matrix(url))

    async def accept(self, token: str, user_id: uuid.UUID) -> AcceptOut:
        await self._limit(user_id, self.settings.ROOMS_ACCEPT_RATE_LIMIT)
        self._gateway()
        async with self.db.user_session(user_id) as session:
            call_id = (
                await session.execute(
                    ACCEPT_INVITE, {"token_hmac": self._invite_hmac(token), "identity": _random_name("p-")}
                )
            ).scalar_one()
        if call_id is None:
            logger.info("Convite recusado")
            raise validation_error(INVALID_INVITE_DETAIL)
        logger.info("Convite aceito")
        return AcceptOut(call_id=call_id)

    async def token(self, call_id: uuid.UUID, user_id: uuid.UUID) -> TokenOut:
        await self._limit(user_id)
        gateway = self._gateway()
        async with self.db.user_session(user_id) as session:
            call, me, _ = await self._load(session, call_id, user_id)
            self._require_open(call)
        jwt = gateway.access_token(
            room=call.livekit_room,
            identity=me.livekit_identity,
            name=DISPLAY_NAMES[me.role],
            ttl_seconds=self.settings.LIVEKIT_TOKEN_TTL_SECONDS,
        )
        return TokenOut(url=gateway.url, token=jwt)

    async def end(self, call_id: uuid.UUID, user_id: uuid.UUID) -> CallOut:
        await self._limit(user_id)
        gateway = self._gateway()
        now = _now()
        async with self.db.user_session(user_id) as session:
            call, me, other = await self._load(session, call_id, user_id)
            self._require_host(me)
            already = call.ended_at is not None
            if not already:
                call.ended_at = now
                call.updated_at = now
        if not already:
            await gateway.delete_room(call.livekit_room)
            logger.info("Chamada encerrada por quem criou")
        return self._out(call, me, other)

    # --- Webhook do LiveKit ------------------------------------------------------------------------

    async def webhook(self, body: bytes, authorization: str | None) -> None:
        await enforce_route_limit(
            self.limiter, self.settings.LIVEKIT_WEBHOOK_RATE_LIMIT, [f"livekit-webhook:ip:{self.ip}"]
        )
        gateway = self._gateway()
        if len(body) > WEBHOOK_MAX_BYTES:
            raise payload_too_large_error()
        if authorization is not None and len(authorization) > WEBHOOK_MAX_AUTH_CHARS:
            authorization = None
        try:
            info = gateway.parse_webhook(body, authorization)
        except WebhookInvalid:
            logger.warning("Webhook do LiveKit recusado: assinatura ou corpo inválido")
            raise unauthorized_error() from None
        if info.event not in WEBHOOK_EVENTS or not info.room:
            return
        async with self.db.session() as session:
            changed = (
                await session.execute(
                    WEBHOOK_EVENT, {"room": info.room[:64], "identity": info.identity[:64], "event": info.event}
                )
            ).scalar_one()
        logger.info("Webhook do LiveKit: %s (%d linhas)", info.event, changed)

    # --- Apoio -------------------------------------------------------------------------------------

    def _invite_hmac(self, token: str) -> bytes:
        return self.crypto.token_hmac("call-invite:" + token)

    async def _load(
        self, session: AsyncSession, call_id: uuid.UUID, user_id: uuid.UUID
    ) -> tuple[Call, CallParticipant, CallParticipant | None]:
        """A chamada e os dois lados, vistos pelo RLS. Quem não participa recebe 404."""
        call = await session.get(Call, call_id)
        if call is None or call.deleted_at is not None:
            raise not_found_error(NOT_FOUND_DETAIL)
        participants = (
            await session.scalars(select(CallParticipant).where(CallParticipant.call_id == call.id))
        ).all()
        me = next((p for p in participants if p.user_id == user_id), None)
        if me is None:
            raise not_found_error(NOT_FOUND_DETAIL)
        other = next((p for p in participants if p.user_id != user_id), None)
        return call, me, other

    @staticmethod
    def _require_host(me: CallParticipant) -> None:
        if me.role != CallRole.HOST:
            raise forbidden_error(HOST_ONLY_DETAIL)

    @staticmethod
    def _require_open(call: Call) -> None:
        if call.ended_at is not None or call.expires_at <= _now():
            raise conflict_error(ENDED_DETAIL)

    @staticmethod
    def _out(call: Call, me: CallParticipant, other: CallParticipant | None) -> CallOut:
        ended = call.ended_at is not None or call.expires_at <= _now()
        has_guest = other is not None
        if me.role == CallRole.GUEST:
            has_guest = True
        present = other is not None and other.joined_at is not None and other.left_at is None
        return CallOut(
            id=call.id,
            role=me.role.value,
            expires_at=call.expires_at,
            ended=ended,
            has_guest=has_guest,
            other_present=present and not ended,
        )
