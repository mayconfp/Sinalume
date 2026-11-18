from pydantic import BaseModel

from src.module.gloss.schemas import GlossMode


class TranscriptionOut(BaseModel):
    texto: str
    duracao_segundos: float


class SpeechGlossOut(BaseModel):
    texto: str
    glosa: str
    tokens: list[str]
    modo: GlossMode
    duracao_segundos: float
