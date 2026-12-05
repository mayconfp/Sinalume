"""Acesso ao LiveKit pelo SDK oficial (livekit-api): token de entrada, webhook e encerrar a sala.

- O token dá acesso a uma sala só, com validade curta, publicando só câmera e microfone. Sem
  `room_admin`, `room_create`, `room_record` nem egress.
- O webhook só é aceito com a assinatura válida (JWT do LiveKit com o SHA-256 do corpo).
- Os erros nunca levam a chave, o segredo, o corpo nem o token.
"""

import datetime
import logging
from dataclasses import dataclass

from livekit import api

logger = logging.getLogger("src.rooms")

# Presença que o webhook registra. Os outros eventos são aceitos e ignorados.
WEBHOOK_EVENTS = frozenset({"participant_joined", "participant_left", "room_finished"})
MAX_PARTICIPANTS = 2
# A sala some do LiveKit depois de vazia por este tempo; a chamada continua até encerrar ou vencer.
EMPTY_TIMEOUT_SECONDS = 300


class WebhookInvalid(Exception):
    """Assinatura ausente ou inválida, ou corpo que não é um evento do LiveKit."""


@dataclass(frozen=True)
class WebhookInfo:
    event: str
    room: str
    identity: str


class LiveKitGateway:
    def __init__(self, url: str, api_key: str, api_secret: str) -> None:
        self._url = url
        self._key = api_key
        self._secret = api_secret
        self._receiver = api.WebhookReceiver(api.TokenVerifier(api_key, api_secret))
        self._api: api.LiveKitAPI | None = None

    @property
    def url(self) -> str:
        return self._url

    def access_token(self, *, room: str, identity: str, name: str, ttl_seconds: int) -> str:
        grants = api.VideoGrants(
            room_join=True,
            room=room,
            can_publish=True,
            can_subscribe=True,
            can_publish_data=True,
            can_publish_sources=["camera", "microphone"],
            can_update_own_metadata=False,
        )
        return (
            api.AccessToken(self._key, self._secret)
            .with_identity(identity)
            .with_name(name)
            .with_grants(grants)
            .with_room_config(
                api.RoomConfiguration(max_participants=MAX_PARTICIPANTS, empty_timeout=EMPTY_TIMEOUT_SECONDS)
            )
            .with_ttl(datetime.timedelta(seconds=ttl_seconds))
            .to_jwt()
        )

    def parse_webhook(self, body: bytes, authorization: str | None) -> WebhookInfo:
        if not authorization:
            raise WebhookInvalid
        try:
            event = self._receiver.receive(body.decode("utf-8"), authorization)
        except Exception:  # noqa: BLE001 - qualquer falha do SDK é assinatura ou corpo inválido
            raise WebhookInvalid from None
        return WebhookInfo(event=event.event, room=event.room.name, identity=event.participant.identity)

    async def delete_room(self, room: str) -> None:
        """Desconecta todos. Falha (sala já fechada, rede) só vai para o log: a chamada já está
        encerrada no banco e o token de entrada não é mais emitido."""
        try:
            if self._api is None:
                self._api = api.LiveKitAPI(self._url, self._key, self._secret)
            await self._api.room.delete_room(api.DeleteRoomRequest(room=room))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Não foi possível fechar a sala no LiveKit: %s", type(exc).__name__)

    async def aclose(self) -> None:
        if self._api is not None:
            await self._api.aclose()
            self._api = None


def create_livekit_gateway(url: str | None, api_key: str, api_secret: str) -> LiveKitGateway | None:
    if url is None:
        return None
    return LiveKitGateway(url, api_key, api_secret)
