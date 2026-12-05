"""Schemas do auth/. Entrada com extra="forbid" e limites em tudo; saída sem campos internos.

Nenhum schema de saída tem password_hash, token_hmac, email_hmac nem family_id.
Nenhum schema de entrada tem `role` (papéis não são obtidos por HTTP).
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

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
# Código do app autenticador: exatamente 6 dígitos ASCII (sem espaços; o front tira antes de enviar).
TotpCode = Annotated[str, Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]
# Código de recuperação: 10 caracteres base32, com ou sem o hífen do meio.
RecoveryCode = Annotated[str, Field(min_length=10, max_length=11, pattern=r"^[A-Za-z2-7]{5}-?[A-Za-z2-7]{5}$")]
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


class _StepUpFactorIn(_In):
    """Reautenticação de ação sensível (docs/architecture.md): com o MFA ativo, o service exige
    um dos dois (código do app ou de recuperação); aqui só se recusa mandar os dois."""

    code: TotpCode | None = None
    recovery_code: RecoveryCode | None = None

    @model_validator(mode="after")
    def _at_most_one_factor(self):
        if self.code is not None and self.recovery_code is not None:
            raise ValueError("informe só um: o código do aplicativo ou um código de recuperação")
        return self


class ChangePasswordIn(_StepUpFactorIn):
    current_password: CurrentPassword
    new_password: NewPassword


class DeleteAccountIn(_StepUpFactorIn):
    password: CurrentPassword


class ExportAccountIn(_StepUpFactorIn):
    password: CurrentPassword


class _SecondFactorIn(_In):
    """Exatamente um dos dois: o código do app ou um código de recuperação."""

    code: TotpCode | None = None
    recovery_code: RecoveryCode | None = None

    @model_validator(mode="after")
    def _one_factor(self):
        if (self.code is None) == (self.recovery_code is None):
            raise ValueError("informe o código do aplicativo ou um código de recuperação")
        return self


class MfaLoginIn(_SecondFactorIn):
    pass


class MfaSetupIn(_In):
    password: CurrentPassword


class MfaEnableIn(_In):
    code: TotpCode


class MfaDisableIn(_SecondFactorIn):
    password: CurrentPassword


class MfaRecoveryCodesIn(_SecondFactorIn):
    password: CurrentPassword


class MessageOut(BaseModel):
    detail: str


class LoginOut(BaseModel):
    detail: str
    next: str
    mfa_required: bool = False


class MfaSetupOut(BaseModel):
    """Só no cadastro, antes da ativação. Depois de ativo, o segredo nunca mais sai da API."""

    secret: str
    otpauth_uri: str
    qr: list[str]


class MfaRecoveryCodesOut(BaseModel):
    detail: str
    recovery_codes: list[str]


class MfaStatusOut(BaseModel):
    enabled: bool
    pending: bool
    recovery_codes_left: int


class UserOut(BaseModel):
    id: uuid.UUID
    role: UserRole
    email: str
    email_verified: bool
    mfa_enabled: bool
    created_at: datetime


class ExportAccountOut(BaseModel):
    email: str
    role: UserRole
    created_at: datetime
    email_verified_at: datetime | None
    terms_version: str
    terms_accepted_at: datetime
    adult_declared_at: datetime
    mfa_enabled_at: datetime | None


class ExportCallOut(BaseModel):
    call_id: uuid.UUID
    role: str
    created_at: datetime
    joined_at: datetime | None
    left_at: datetime | None
    ended_at: datetime | None


class ExportEventOut(BaseModel):
    action: str
    created_at: datetime


class AccountExportOut(BaseModel):
    """Tudo o que o Sinalume guarda da pessoa (LGPD, art. 18), sem hashes, segredos nem IDs internos de
    sessão. Áudio, vídeo, transcrições e sinais não aparecem porque nunca são guardados."""

    exported_at: datetime
    account: ExportAccountOut
    sessions: list["SessionOut"]
    calls: list[ExportCallOut]
    events: list[ExportEventOut]


class SessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_used_at: datetime | None
    device_label: str | None
    current: bool


AccountExportOut.model_rebuild()
