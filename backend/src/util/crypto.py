"""HMAC-SHA256 para busca e tokens, Fernet (MultiFernet) para dados em repouso.

- Tokens, OTPs e e-mails de busca ficam no banco só como HMAC-SHA256 (32 bytes).
- Comparação de segredos sempre com `hmac.compare_digest`.
- `FERNET_KEYS`: chaves separadas por vírgula, a mais nova primeiro (cifra com ela, decifra com todas).
"""

import hashlib
import hmac
import secrets
import unicodedata

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

TOKEN_BYTES = 32


class DecryptionError(RuntimeError):
    pass


def hmac_sha256(key: str, value: str) -> bytes:
    return hmac.new(key.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).digest()


def new_token() -> str:
    """Token opaco para refresh, reset e verificação (32 bytes aleatórios, base64url)."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def safe_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def normalize_email(value: str) -> str:
    """strip + NFKC + minúsculas. A validação do formato fica nos schemas (email-validator)."""
    return unicodedata.normalize("NFKC", value.strip()).lower()


class Crypto:
    """Agrupa as chaves de HMAC e Fernet lidas do Settings (ou do seed_admin)."""

    def __init__(self, hmac_key: str, fernet_keys: str) -> None:
        keys = [key.strip() for key in fernet_keys.split(",") if key.strip()]
        self._hmac_key = hmac_key
        self._fernet = MultiFernet([Fernet(key) for key in keys])

    def email_hmac(self, normalized_email: str) -> bytes:
        return hmac_sha256(self._hmac_key, "email:" + normalized_email)

    def token_hmac(self, token: str) -> bytes:
        return hmac_sha256(self._hmac_key, "token:" + token)

    def recovery_code_hmac(self, user_id: object, normalized_code: str) -> bytes:
        """Ligado ao usuário: o mesmo código em duas contas dá HMACs diferentes."""
        return hmac_sha256(self._hmac_key, f"mfa-recovery:{user_id}:{normalized_code}")

    def mfa_ticket_hmac(self, ticket: str) -> bytes:
        return hmac_sha256(self._hmac_key, "mfa-ticket:" + ticket)

    def ip_hmac(self, ip: str) -> bytes:
        return hmac_sha256(self._hmac_key, "ip:" + ip)

    def key_id(self, value: bytes) -> str:
        """Chave curta e estável para o Redis (nunca o e-mail ou o IP em claro)."""
        return value.hex()[:32]

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            raise DecryptionError("valor cifrado inválido") from None
