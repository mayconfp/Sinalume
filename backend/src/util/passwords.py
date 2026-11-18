"""Senhas: Argon2id (pwdlib, parâmetros padrão: m=64 MiB, t=3, p=4) e política.

O hash custa ~100 ms de CPU: nas rotas, sempre por `hash_password_async` / `verify_password_async`
(em thread), para não travar o event loop.

Lista de senhas comuns (`data/common_passwords.txt`): as 10.000 mais frequentes com 12+ caracteres
(após NFKC + minúsculas) da xato-net-10-million-passwords-1000000.txt do SecLists (licença MIT),
commit c205c36a445bff37f8e58a9ec829105cd4975c58. sha256 do arquivo de origem:
424a3e03a17df0a2bc2b3ca749d81b04e79d59cb7aeec8876a5a3f308d0caf51. Nada é enviado a serviços externos.
"""

import asyncio
import secrets
import unicodedata
from functools import cache
from pathlib import Path

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
COMMON_PASSWORDS_FILE = Path(__file__).resolve().parent / "data" / "common_passwords.txt"

PASSWORD_HASHER = PasswordHash((Argon2Hasher(),))


def normalize_password(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


@cache
def common_passwords() -> frozenset[str]:
    # splitlines: funciona com LF ou CRLF (o .gitattributes já força LF neste arquivo).
    return frozenset(COMMON_PASSWORDS_FILE.read_text(encoding="utf-8").splitlines()) - {""}


def password_length_problem(password: str) -> str | None:
    length = len(normalize_password(password))
    if length < MIN_PASSWORD_LENGTH:
        return f"A senha precisa ter ao menos {MIN_PASSWORD_LENGTH} caracteres"
    if length > MAX_PASSWORD_LENGTH:
        return f"A senha pode ter no máximo {MAX_PASSWORD_LENGTH} caracteres"
    return None


def password_policy_problem(password: str, email: str | None = None) -> str | None:
    """Mensagem genérica (sem ecoar a senha) ou None. Sem regras de composição."""
    problem = password_length_problem(password)
    if problem:
        return problem
    lowered = normalize_password(password).lower()
    if lowered in common_passwords():
        return "Essa senha é muito comum. Escolha outra"
    if email:
        normalized_email = unicodedata.normalize("NFKC", email).lower()
        if lowered in (normalized_email, normalized_email.split("@", 1)[0]):
            return "A senha não pode ser igual ao e-mail"
    return None


def hash_password(password: str) -> str:
    return PASSWORD_HASHER.hash(normalize_password(password))


def verify_password(password: str, password_hash: str) -> tuple[bool, str | None]:
    """(válida, novo_hash). O novo hash vem quando os parâmetros do Argon2 mudaram (rehash)."""
    return PASSWORD_HASHER.verify_and_update(normalize_password(password), password_hash)


@cache
def dummy_hash() -> str:
    """Hash fictício: e-mail inexistente também paga uma verificação Argon2 (tempo constante)."""
    return PASSWORD_HASHER.hash(secrets.token_urlsafe(32))


async def hash_password_async(password: str) -> str:
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, password_hash: str | None) -> tuple[bool, str | None]:
    if password_hash is None:
        await asyncio.to_thread(verify_password, password, dummy_hash())
        return False, None
    return await asyncio.to_thread(verify_password, password, password_hash)
