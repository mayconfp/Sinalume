"""Entrada e saída do assistant/. A entrada é texto livre, mas só a pergunta: nunca conversa, transcrição,
glosa reconhecida nem dado de outra pessoa (docs/adr/011-assistente-com-agno.md)."""

import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_PERGUNTA = 500
MAX_RESPOSTA = 800
MAX_SINAIS = 5


class PerguntaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pergunta: str = Field(min_length=1, max_length=MAX_PERGUNTA)

    @field_validator("pergunta")
    @classmethod
    def _texto(cls, value: str) -> str:
        value = unicodedata.normalize("NFC", value).strip()
        if any(unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs") and char != "\n" for char in value):
            raise ValueError("caracteres de controle")
        if not any(char.isalpha() for char in value):
            raise ValueError("pergunta sem palavras")
        return value


class SinalMostrado(BaseModel):
    nome: str = Field(max_length=105)
    avatar: list[str] = Field(min_length=1, max_length=4)
    """A glosa que o avatar sinaliza (nomes exatos do VLibras, conferidos no servidor)."""
    reconhecido: bool
    """Se a câmera reconhece este sinal (pela lista do servidor, nunca pelo texto do modelo)."""


class RespostaOut(BaseModel):
    resposta: str = Field(max_length=MAX_RESPOSTA)
    sinais: list[SinalMostrado] = Field(max_length=MAX_SINAIS)
