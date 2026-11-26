"""TOTP (RFC 6238) sobre HOTP (RFC 4226), só com a biblioteca padrão. Ver docs/architecture.md.

- SHA-1, 6 dígitos, passo de 30 s: o padrão que os aplicativos autenticadores aceitam.
- Segredo de 160 bits em base32 (sem `=`).
- `matching_step` aceita ±1 passo e devolve o passo do código. O anti-replay (recusar passos iguais
  ou anteriores ao último aceito) fica no banco, com uma troca atômica.
- Códigos de recuperação: 10 caracteres base32 (50 bits), mostrados como `ABCDE-FGHIJ`.
"""

import base64
import hashlib
import hmac
import secrets
import time
from urllib.parse import quote, urlencode

DIGITS = 6
PERIOD = 30
WINDOW = 1  # passos aceitos antes e depois do atual
SECRET_BYTES = 20
ISSUER = "Sinalume"
RECOVERY_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
RECOVERY_LENGTH = 10
RECOVERY_COUNT = 10


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


def _key(secret_b32: str) -> bytes:
    padded = secret_b32 + "=" * (-len(secret_b32) % 8)
    return base64.b32decode(padded, casefold=False)


def hotp(key: bytes, counter: int, digits: int = DIGITS, digest=hashlib.sha1) -> str:
    mac = hmac.new(key, counter.to_bytes(8, "big"), digest).digest()
    offset = mac[-1] & 0x0F
    value = int.from_bytes(mac[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(value % 10**digits).zfill(digits)


def _now() -> float:
    return time.time()


def step_at(timestamp: float) -> int:
    return int(timestamp // PERIOD)


def code_at(secret_b32: str, step: int) -> str:
    return hotp(_key(secret_b32), step)


def matching_step(secret_b32: str, code: str, now: float | None = None) -> int | None:
    """Passo (dentro de ±WINDOW) cujo código confere, ou None. Compara todos, em tempo constante."""
    current = step_at(_now() if now is None else now)
    key = _key(secret_b32)
    found = None
    for step in range(current - WINDOW, current + WINDOW + 1):
        if hmac.compare_digest(hotp(key, step).encode("ascii"), code.encode("ascii")) and found is None:
            found = step
    return found


def provisioning_uri(secret_b32: str, account: str) -> str:
    label = quote(f"{ISSUER}:{account}", safe="")
    query = urlencode(
        {"secret": secret_b32, "issuer": ISSUER, "algorithm": "SHA1", "digits": DIGITS, "period": PERIOD}
    )
    return f"otpauth://totp/{label}?{query}"


def new_recovery_codes(count: int = RECOVERY_COUNT) -> list[str]:
    codes = set()
    while len(codes) < count:
        raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_LENGTH))
        codes.add(f"{raw[:5]}-{raw[5:]}")
    return sorted(codes)


def normalize_recovery_code(code: str) -> str:
    return code.replace("-", "").upper()
