"""Entrada e saída do rooms/. Entradas com extra="forbid"; saídas só com o que a tela usa."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# secrets.token_urlsafe(32): 43 caracteres base64url.
INVITE_TOKEN_LENGTH = 43
INVITE_TOKEN_PATTERN = r"^[A-Za-z0-9_-]{43}$"


class InviteAcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Tamanho fixo e alfabeto base64url: regex ancorada e linear (sem ReDoS).
    token: str = Field(min_length=INVITE_TOKEN_LENGTH, max_length=INVITE_TOKEN_LENGTH, pattern=INVITE_TOKEN_PATTERN)


class CallOut(BaseModel):
    id: uuid.UUID
    role: Literal["host", "guest"]
    expires_at: datetime
    ended: bool
    # Se a outra pessoa já aceitou o convite e se está na sala agora.
    has_guest: bool
    other_present: bool


class InviteOut(BaseModel):
    # O link é montado no servidor (APP_PUBLIC_URL fixo), com o token depois do '#'. Aparece só aqui.
    url: str
    expires_at: datetime
    # O mesmo link em QR (matriz de "0"/"1", como no MFA): o front desenha em <svg>, sem imagem nem lib.
    qr: list[str]


class AcceptOut(BaseModel):
    call_id: uuid.UUID


class TokenOut(BaseModel):
    url: str
    token: str
