from pydantic import BaseModel, Field

from src.module.gloss.normalize import MAX_TOKEN_CHARS

# Folga sobre os 30 sinais de hoje, para um modelo maior não quebrar a resposta.
MAX_SINAIS_VOCABULARIO = 200


class Candidato(BaseModel):
    sinal: str = Field(max_length=64)
    probabilidade: float = Field(ge=0.0, le=1.0)


class ClassificacaoOut(BaseModel):
    sinal: str | None = Field(default=None, max_length=64)
    """O sinal reconhecido; None quando é "nenhum sinal" ou fica abaixo do limite de confiança."""
    candidatos: list[Candidato] = Field(max_length=3)


class SinalOut(BaseModel):
    nome: str = Field(max_length=64)
    avatar: list[str] | None = Field(default=None, max_length=4)
    """A glosa que o avatar sinaliza (nomes exatos do VLibras); None quando o avatar não tem o sinal."""


class VocabularioOut(BaseModel):
    sinais: list[SinalOut] = Field(max_length=MAX_SINAIS_VOCABULARIO)


def sinal_out(nome: str, avatar: tuple[str, ...] | None) -> SinalOut:
    if avatar is not None and any(len(token) > MAX_TOKEN_CHARS for token in avatar):
        avatar = None
    return SinalOut(nome=nome, avatar=list(avatar) if avatar is not None else None)
