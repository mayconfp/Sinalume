"""Saída da glosa: só o alfabeto dos nomes de sinais do VLibras, com o nome exato do bundle.

O alfabeto foi levantado dos 23.397 nomes de bundle (2018.3.1). Nada fora dele chega ao avatar
ou ao front: HTML, emoji, caracteres de controle e texto em outros alfabetos são removidos.
Conferência caractere a caractere, sem regex.
"""

import unicodedata
from collections.abc import Iterable, Mapping

GLOSS_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_&()+-[]$%{}ÀÁÂÃÇÈÉÊÍÑÓÔÕÚÜ")
# O maior nome de bundle tem 105 caracteres.
MAX_TOKEN_CHARS = 105


def clean_token(token: str) -> str:
    """NFC, maiúsculas e só os caracteres do alfabeto. Pode devolver vazio."""
    upper = unicodedata.normalize("NFC", unicodedata.normalize("NFC", token).upper())
    return "".join(char for char in upper if char in GLOSS_ALPHABET)[:MAX_TOKEN_CHARS]


def normalize_tokens(tokens: Iterable[str], bundle_index: Mapping[str, str]) -> list[str]:
    """Limpa cada token e troca pelo nome exato do bundle quando ele existe (90 nomes são NFD)."""
    result = []
    for token in tokens:
        cleaned = clean_token(token)
        if cleaned:
            result.append(bundle_index.get(cleaned, cleaned))
    return result
