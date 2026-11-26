"""JWT de acesso (PyJWT, HS256 fixo na decodificação).

Claims: iss, aud, sub (UUID do usuário), sid (família da sessão, estável entre rotações do refresh,
para a denylist cobrir também os access tokens emitidos antes da última rotação), jti, role, mfa
(a sessão passou pelo segundo fator), iat, exp.
Sem e-mail nem outro dado pessoal.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

ALGORITHM = "HS256"
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub", "sid", "jti", "role", "mfa"]


class InvalidAccessToken(Exception):
    pass


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    role: str
    mfa: bool
    expires_at: datetime


def encode_access_token(
    *,
    secret: str,
    issuer: str,
    audience: str,
    ttl: timedelta,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    role: str,
    mfa: bool = False,
) -> str:
    now = datetime.now(UTC)
    payload = {
        "iss": issuer,
        "aud": audience,
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": uuid.uuid4().hex,
        "role": role,
        "mfa": bool(mfa),
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def _strict_bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError("mfa inválido")
    return value


def decode_access_token(token: str, *, secret: str, issuer: str, audience: str) -> AccessClaims:
    if not token or len(token) > 2048:
        raise InvalidAccessToken
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            audience=audience,
            issuer=issuer,
            options={"require": REQUIRED_CLAIMS},
        )
        return AccessClaims(
            user_id=uuid.UUID(str(payload["sub"])),
            session_id=uuid.UUID(str(payload["sid"])),
            role=str(payload["role"]),
            mfa=_strict_bool(payload["mfa"]),
            expires_at=datetime.fromtimestamp(int(payload["exp"]), UTC),
        )
    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise InvalidAccessToken from None
