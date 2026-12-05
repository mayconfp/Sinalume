"""Peças de segurança do auth/ que não tocam no banco: cookies, CSRF, Origin, força bruta e denylist.

Cookies (iguais em dev e produção; navegadores aceitam Secure em http://localhost):
- __Host-sl_at   access JWT   HttpOnly; Secure; SameSite=Strict; Path=/
- __Secure-sl_rt refresh      HttpOnly; Secure; SameSite=Strict; Path=/auth (só viaja para o auth)
- __Host-sl_csrf CSRF         legível pelo JS; Secure; SameSite=Strict; Path=/
- __Host-sl_mfa  tíquete MFA  HttpOnly; Secure; SameSite=Strict; Path=/ (só entre a senha e o código)

CSRF: double submit ligado à sessão. Valor = "<nonce>.<HMAC(CSRF_SECRET_KEY, sid.nonce)>".
Antes do login (cadastro, login, esqueci a senha...), a checagem é de Origin/Referer contra o CORS.
"""

import base64
import hashlib
import hmac
import secrets
import uuid
from urllib.parse import urlsplit

from fastapi import Request, Response
from starlette.requests import HTTPConnection

from src.core.kv import KeyValueStore

ACCESS_COOKIE = "__Host-sl_at"
REFRESH_COOKIE = "__Secure-sl_rt"
CSRF_COOKIE = "__Host-sl_csrf"
# Tíquete do segundo passo do login (MFA): opaco, de uso único, 5 minutos.
MFA_COOKIE = "__Host-sl_mfa"
MFA_TICKET_TTL_SECONDS = 300
CSRF_HEADER = "X-CSRF-Token"
REFRESH_COOKIE_PATH = "/auth"
MAX_COOKIE_LENGTH = 2048

# --- Cookies ----------------------------------------------------------------------------------------


def set_session_cookies(
    response: Response, *, access_token: str, access_max_age: int, refresh_token: str, refresh_max_age: int,
    csrf_token: str,
) -> None:
    response.set_cookie(
        ACCESS_COOKIE, access_token, max_age=access_max_age, path="/", secure=True, httponly=True, samesite="strict"
    )
    response.set_cookie(
        REFRESH_COOKIE, refresh_token, max_age=refresh_max_age, path=REFRESH_COOKIE_PATH, secure=True,
        httponly=True, samesite="strict",
    )
    response.set_cookie(
        CSRF_COOKIE, csrf_token, max_age=refresh_max_age, path="/", secure=True, httponly=False, samesite="strict"
    )


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH, secure=True, httponly=True, samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=True, httponly=False, samesite="strict")


def set_mfa_cookie(response: Response, ticket: str) -> None:
    response.set_cookie(
        MFA_COOKIE, ticket, max_age=MFA_TICKET_TTL_SECONDS, path="/", secure=True, httponly=True, samesite="strict"
    )


def clear_mfa_cookie(response: Response) -> None:
    response.delete_cookie(MFA_COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def read_cookie(request: HTTPConnection, name: str) -> str | None:
    value = request.cookies.get(name)
    if not value or len(value) > MAX_COOKIE_LENGTH:
        return None
    return value


# --- CSRF -------------------------------------------------------------------------------------------


def _csrf_mac(secret: str, session_id: uuid.UUID, nonce: str) -> str:
    digest = hmac.new(secret.encode(), f"{session_id}.{nonce}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def new_csrf_token(secret: str, session_id: uuid.UUID) -> str:
    nonce = secrets.token_urlsafe(16)
    return f"{nonce}.{_csrf_mac(secret, session_id, nonce)}"


def csrf_double_submit_ok(request: Request) -> str | None:
    """Header igual ao cookie (tempo constante). Devolve o token, ou None."""
    header = request.headers.get(CSRF_HEADER, "")
    cookie = read_cookie(request, CSRF_COOKIE) or ""
    if not header or not cookie or len(header) > MAX_COOKIE_LENGTH:
        return None
    if not hmac.compare_digest(header.encode(), cookie.encode()):
        return None
    return cookie


def csrf_bound_to_session(secret: str, token: str, session_id: uuid.UUID) -> bool:
    nonce, _, mac = token.partition(".")
    if not nonce or not mac:
        return False
    return hmac.compare_digest(mac.encode(), _csrf_mac(secret, session_id, nonce).encode())


def origin_allowed(request: Request, allowed_origins: list[str]) -> bool:
    """CSRF de login: Origin (ou, sem ele, a origem do Referer) precisa estar na lista do CORS."""
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer", "")
        if not referer or len(referer) > 2048:
            return False
        parts = urlsplit(referer)
        if not parts.scheme or not parts.netloc:
            return False
        origin = f"{parts.scheme}://{parts.netloc}"
    return origin in allowed_origins


# --- Redirecionamento -------------------------------------------------------------------------------


def safe_next(value: str | None) -> str:
    """Só caminhos internos: começa com '/', não com '//' nem '/\\', sem esquema, sem controle."""
    if not value or len(value) > 512:
        return "/"
    if not value.startswith("/") or value.startswith(("//", "/\\")) or "\\" in value:
        return "/"
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return "/"
    return value


# --- Força bruta (bloqueio progressivo) -------------------------------------------------------------

EMAIL_FAILURES_TTL = 24 * 3600
EMAIL_FREE_ATTEMPTS = 5
EMAIL_FIRST_LOCK = 60
EMAIL_MAX_LOCK = 3600
IP_WINDOW = 15 * 60
IP_MAX_FAILURES = 30
IP_LOCK = 15 * 60


class LoginThrottle:
    """Contadores por HMAC do e-mail e por IP. Vale também para e-mail inexistente (sem oráculo).

    `prefix` separa os contadores: "bf" para a senha, "bf-mfa" para o segundo fator (por usuário).
    """

    def __init__(self, kv: KeyValueStore, prefix: str = "bf") -> None:
        self.kv = kv
        self.prefix = prefix

    async def retry_after(self, email_key: str, ip: str) -> int | None:
        p = self.prefix
        wait = max(await self.kv.ttl(f"{p}:email:{email_key}:lock"), await self.kv.ttl(f"{p}:ip:{ip}:lock"))
        return wait or None

    async def failure(self, email_key: str, ip: str) -> None:
        p = self.prefix
        failures = await self.kv.incr(f"{p}:email:{email_key}:fails", EMAIL_FAILURES_TTL)
        if failures >= EMAIL_FREE_ATTEMPTS:
            lock = min(EMAIL_FIRST_LOCK * 2 ** (failures - EMAIL_FREE_ATTEMPTS), EMAIL_MAX_LOCK)
            await self.kv.set(f"{p}:email:{email_key}:lock", "1", lock)
        ip_failures = await self.kv.incr(f"{p}:ip:{ip}:fails", IP_WINDOW)
        if ip_failures >= IP_MAX_FAILURES:
            await self.kv.set(f"{p}:ip:{ip}:lock", "1", IP_LOCK)

    async def success(self, email_key: str) -> None:
        p = self.prefix
        await self.kv.delete(f"{p}:email:{email_key}:fails", f"{p}:email:{email_key}:lock")


def mfa_throttle(kv: KeyValueStore) -> LoginThrottle:
    """Bloqueio progressivo do segundo fator, com contadores próprios (chave: `user-<id>`)."""
    return LoginThrottle(kv, prefix="bf-mfa")


# --- Denylist de sessões (revogação imediata do access token) ---------------------------------------


async def deny_sessions(kv: KeyValueStore, session_ids: list[uuid.UUID], ttl_seconds: int) -> None:
    for session_id in session_ids:
        await kv.set(f"deny:sid:{session_id}", "1", ttl_seconds)


async def is_session_denied(kv: KeyValueStore, session_id: uuid.UUID) -> bool:
    return await kv.get(f"deny:sid:{session_id}") is not None


def client_ip(request: HTTPConnection) -> str:
    return request.client.host if request.client else "desconhecido"
