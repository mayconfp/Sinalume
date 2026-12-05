"""Frase → voz (docs/architecture.md), com o Piper rodando no próprio servidor.

O texto e o áudio só existem em memória durante a requisição: nada vai para disco, banco ou log. O log
registra só o tamanho do texto, a duração do áudio e o tempo. O texto passa por um alfabeto fechado
(letras, números, espaço e pontuação comum): o Piper lê `[[ ... ]]` como fonemas crus, e nada além de
texto de frase precisa chegar a ele.
"""

import io
import logging
import time
import unicodedata
import uuid
import wave
from dataclasses import dataclass
from typing import Any

from src.core.config import Settings
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import service_unavailable_error, validation_error
from src.ml.executor import InferenceBusy, InferenceExecutor, InferenceTimeout
from src.ml.registry import ModelRegistry
from src.module.gloss.service import BUSY_DETAIL

logger = logging.getLogger("src.tts")

PONTUACAO = frozenset(" .,!?;:'\"-()%/+$€ºª°…–—¡¿")


def texto_valido(texto: str, max_chars: int) -> str | None:
    """O texto em NFC, sem espaços nas pontas, ou None se tiver algo fora do alfabeto ou do tamanho."""
    texto = unicodedata.normalize("NFC", texto).strip()
    if not texto or len(texto) > max_chars:
        return None
    for char in texto:
        if not (char.isalpha() or char.isdecimal() or char in PONTUACAO):
            return None
    if not any(char.isalnum() for char in texto):
        return None
    return texto


def sintetizar(voz: Any, trava: Any, texto: str) -> tuple[bytes, float]:
    """Roda no executor: o WAV inteiro em memória e a duração em segundos."""
    buffer = io.BytesIO()
    with trava, wave.open(buffer, "wb") as wav:
        voz.synthesize_wav(texto, wav)
        frames, taxa = wav.getnframes(), wav.getframerate()
    return buffer.getvalue(), (frames / taxa if taxa else 0.0)


@dataclass
class TtsService:
    settings: Settings
    models: ModelRegistry
    executor: InferenceExecutor
    limiter: RateLimiter
    ip: str

    async def falar(self, texto: str, user_id: uuid.UUID) -> bytes:
        await enforce_route_limit(
            self.limiter, self.settings.TTS_RATE_LIMIT, [f"tts:user:{user_id}", f"tts:ip:{self.ip}"]
        )
        if not self.settings.TTS_ENABLED or self.models.tts is None:
            raise service_unavailable_error()
        limpo = texto_valido(texto, self.settings.TTS_MAX_CHARS)
        if limpo is None:
            raise validation_error("Texto inválido para a voz")

        inicio = time.perf_counter()
        try:
            audio, duracao = await self.executor.run(
                sintetizar, self.models.tts, self.models.tts_lock, limpo, timeout=self.settings.TTS_TIMEOUT_SECONDS
            )
        except InferenceBusy:
            raise service_unavailable_error(BUSY_DETAIL) from None
        except InferenceTimeout:
            logger.warning("Voz passou do tempo limite (%.0f s)", self.settings.TTS_TIMEOUT_SECONDS)
            raise service_unavailable_error() from None
        logger.info(
            "Voz: %d caracteres, %.1f s de áudio, em %.0f ms",
            len(limpo), duracao, (time.perf_counter() - inicio) * 1000,
        )
        return audio
