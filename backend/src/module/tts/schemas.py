"""Entrada do tts/. A saída é o próprio WAV (audio/wav), sem JSON."""

from pydantic import BaseModel, ConfigDict, Field

from src.core.config import TTS_MAX_CHARS_LIMIT


class FalaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # O teto daqui é o absoluto; o service confere o TTS_MAX_CHARS e o alfabeto.
    texto: str = Field(min_length=1, max_length=TTS_MAX_CHARS_LIMIT)
