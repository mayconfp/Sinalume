from pydantic import BaseModel, Field


class Candidato(BaseModel):
    sinal: str = Field(max_length=64)
    probabilidade: float = Field(ge=0.0, le=1.0)


class ClassificacaoOut(BaseModel):
    sinal: str | None = Field(default=None, max_length=64)
    """O sinal reconhecido; None quando é "nenhum sinal" ou fica abaixo do limite de confiança."""
    candidatos: list[Candidato] = Field(max_length=3)
