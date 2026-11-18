import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.config import GLOSS_MAX_CHARS_LIMIT

GlossMode = Literal["regras", "neural"]
ALLOWED_CONTROL = frozenset("\t\n\r")


def clean_portuguese_text(value: str) -> str:
    """NFC e sem espaços nas pontas. Caracteres de controle (exceto tab e quebra de linha) são recusados."""
    if any(unicodedata.category(char) == "Cc" and char not in ALLOWED_CONTROL for char in value):
        raise ValueError("caracteres de controle não são permitidos")
    value = unicodedata.normalize("NFC", value).strip()
    if not value:
        raise ValueError("texto vazio")
    return value


class GlossIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Teto absoluto aqui; o limite configurado (GLOSS_MAX_CHARS) é conferido no service.
    texto: str = Field(min_length=1, max_length=GLOSS_MAX_CHARS_LIMIT)

    @field_validator("texto")
    @classmethod
    def _clean(cls, value: str) -> str:
        return clean_portuguese_text(value)


class GlossOut(BaseModel):
    glosa: str
    tokens: list[str]
    modo: GlossMode
