"""Schemas do auth/. Entrada com extra="forbid" e limites em tudo; saída sem campos internos.

Nenhum schema de saída tem password_hash, token_hmac, email_hmac nem family_id.
Nenhum schema de entrada tem `role` (papéis não são obtidos por HTTP).
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from src.module.auth.model import UserRole
from src.util.crypto import normalize_email
from src.util.passwords import MAX_PASSWORD_LENGTH, password_length_problem

MAX_EMAIL_LENGTH = 254
MAX_TOKEN_LENGTH = 128


def _check_email(value: str) -> str:
    normalized = normalize_email(value)
    try:
        result = validate_email(normalized, check_deliverability=False)
    except EmailNotValidError:
        raise ValueError("e-mail inválido") from None
    return result.normalized.lower()


def parse_email(value: str) -> str:
    """Normaliza e valida (também usado pelos scripts de operação). ValueError se inválido."""
    if len(value) > MAX_EMAIL_LENGTH:
        raise ValueError("e-mail inválido")
    return _check_email(value)


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("caractere inválido")
    return value


def _check_new_password(value: str) -> str:
    problem = password_length_problem(value)
    if problem:
        raise ValueError(problem)
    return value


Email = Annotated[str, Field(min_length=3, max_length=MAX_EMAIL_LENGTH), AfterValidator(_check_email)]
# Senha atual (login, confirmação): só o teto, sem política (a política vale para senha nova).
CurrentPassword = Annotated[str, Field(min_length=1, max_length=MAX_PASSWORD_LENGTH), AfterValidator(_no_nul)]
NewPassword = Annotated[
    str, Field(min_length=1, max_length=MAX_PASSWORD_LENGTH), AfterValidator(_no_nul), AfterValidator(_check_new_password)
]
OpaqueToken = Annotated[str, Field(min_length=16, max_length=MAX_TOKEN_LENGTH, pattern=r"^[A-Za-z0-9_-]+$")]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class RegisterIn(_In):
    email: Email
    password: NewPassword
    accept_terms: Literal[True]
    # Declaração de maioridade (decisão 5): o fluxo com responsável entra antes do módulo dataset/.
    adult_declaration: Literal[True]


class VerifyEmailIn(_In):
    token: OpaqueToken


class LoginIn(_In):
    email: Email
    password: CurrentPassword
    next: str | None = Field(default=None, max_length=512)


class ForgotPasswordIn(_In):
    email: Email


class ResetPasswordIn(_In):
    token: OpaqueToken
    new_password: NewPassword


class ChangePasswordIn(_In):
    current_password: CurrentPassword
    new_password: NewPassword


class DeleteAccountIn(_In):
    password: CurrentPassword


class MessageOut(BaseModel):
    detail: str


class LoginOut(BaseModel):
    detail: str
    next: str


class UserOut(BaseModel):
    id: uuid.UUID
    role: UserRole
    email: str
    email_verified: bool
    created_at: datetime


class SessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_used_at: datetime | None
    device_label: str | None
    current: bool
