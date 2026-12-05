"""Entrada e saída do translation/. A entrada é só glosa validada, nunca texto livre (docs/ai-and-translation.md)."""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from src.module.gloss.normalize import GLOSS_ALPHABET, MAX_TOKEN_CHARS

MAX_GLOSS_TOKENS = 40
NO_SIGN = "_NENHUM"


def _nfc(value: object) -> object:
    return unicodedata.normalize("NFC", value) if isinstance(value, str) else value


def _check_token(value: str) -> str:
    # Recusa, não conserta: minúscula, espaço, HTML ou emoji indicam que não veio do classificador.
    if any(char not in GLOSS_ALPHABET for char in value):
        raise ValueError("token fora do alfabeto de glosa")
    if value == NO_SIGN:
        raise ValueError("token sem sinal")
    return value


GlossToken = Annotated[
    str,
    BeforeValidator(_nfc),
    Field(min_length=1, max_length=MAX_TOKEN_CHARS),
    AfterValidator(_check_token),
]


class TranslationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tokens: list[GlossToken] = Field(min_length=1, max_length=MAX_GLOSS_TOKENS)


class TranslationOut(BaseModel):
    frase: str
    glosa: str
