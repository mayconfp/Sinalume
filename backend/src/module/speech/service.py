"""Áudio → texto (e, na rota encadeada, → glosa). O áudio só existe em memória durante a requisição:
nada vai para disco, banco ou log. Os logs registram só tamanho, duração e tempo."""

import logging
import time
import uuid
from dataclasses import dataclass

from src.core.config import Settings
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import (
    payload_too_large_error,
    service_unavailable_error,
    unsupported_media_type_error,
    validation_error,
)
from src.ml.executor import InferenceBusy, InferenceExecutor, InferenceTimeout
from src.ml.registry import ModelRegistry
from src.module.gloss.service import BUSY_DETAIL, GlossService
from src.module.speech.audio import (
    SAMPLE_RATE,
    AudioFormat,
    AudioTooLong,
    InvalidAudio,
    decode_limited,
    sniff_format,
)
from src.module.speech.remote import RemoteTranscriber, RemoteTranscriptionError, encode_wav, speech_only
from src.module.speech.schemas import SpeechGlossOut, TranscriptionOut
from src.module.speech.transcribe import Transcription, transcribe_audio

logger = logging.getLogger("src.speech")


def process_audio(
    models: ModelRegistry, data: bytes, audio_format: AudioFormat, max_seconds: float, max_chars: int
) -> Transcription:
    """Roda no executor: decodifica (com limite de duração) e transcreve."""
    audio = decode_limited(data, audio_format, max_seconds)
    return transcribe_audio(models.whisper, audio, max_chars)


def prepare_remote(data: bytes, audio_format: AudioFormat, max_seconds: float) -> tuple[bytes | None, float]:
    """Roda no executor: decodifica, guarda só a fala e codifica em WAV. None se não houver fala."""
    audio = decode_limited(data, audio_format, max_seconds)
    duration = round(audio.size / SAMPLE_RATE, 2)
    speech = speech_only(audio)
    return (encode_wav(speech) if speech.size else None), duration


@dataclass
class SpeechService:
    settings: Settings
    models: ModelRegistry
    executor: InferenceExecutor
    limiter: RateLimiter
    gloss: GlossService
    ip: str
    # Só com TRANSCRIPTION_PROVIDER=groq; no modo local, o Whisper do registry.
    remote: RemoteTranscriber | None = None

    async def _transcribe(self, data: bytes, user_id: uuid.UUID) -> Transcription:
        # Um contador só para as duas rotas de áudio (o Whisper é o custo).
        await enforce_route_limit(
            self.limiter, self.settings.SPEECH_RATE_LIMIT, [f"speech:user:{user_id}", f"speech:ip:{self.ip}"]
        )
        if not data:
            raise validation_error("Áudio vazio")
        if len(data) > self.settings.SPEECH_MAX_BYTES:
            raise payload_too_large_error()
        audio_format = sniff_format(data)
        if audio_format is None:
            raise unsupported_media_type_error("Formato de áudio não suportado")

        started = time.perf_counter()
        try:
            if self.settings.TRANSCRIPTION_PROVIDER == "groq":
                result = await self._transcribe_remote(data, audio_format)
            else:
                result = await self.executor.run(
                    process_audio,
                    self.models,
                    data,
                    audio_format,
                    self.settings.SPEECH_MAX_SECONDS,
                    self.settings.SPEECH_MAX_TEXT_CHARS,
                    timeout=self.settings.SPEECH_TIMEOUT_SECONDS,
                )
        except InvalidAudio:
            raise validation_error("Áudio inválido") from None
        except AudioTooLong:
            raise validation_error("Áudio mais longo que o permitido") from None
        except InferenceBusy:
            raise service_unavailable_error(BUSY_DETAIL) from None
        except InferenceTimeout:
            logger.warning("Transcrição passou do tempo limite (%.0f s)", self.settings.SPEECH_TIMEOUT_SECONDS)
            raise service_unavailable_error() from None
        logger.info(
            "Transcrição: %s, %d bytes, %.1f s de áudio, %d segmentos, %d caracteres, em %.0f ms",
            audio_format, len(data), result.duration_seconds, len(result.segments), len(result.text),
            (time.perf_counter() - started) * 1000,
        )
        return result

    async def _transcribe_remote(self, data: bytes, audio_format: AudioFormat) -> Transcription:
        if self.remote is None:
            raise service_unavailable_error()
        # A decodificação e o VAD usam o executor; a espera pela rede, não (não prende um slot).
        wav, duration = await self.executor.run(
            prepare_remote, data, audio_format, self.settings.SPEECH_MAX_SECONDS,
            timeout=self.settings.SPEECH_TIMEOUT_SECONDS,
        )
        if wav is None:
            # Sem fala: não gasta chamada nem arrisca frase inventada.
            return Transcription(text="", duration_seconds=duration, segments=())
        try:
            return await self.remote.transcribe(wav, duration, self.settings.SPEECH_MAX_TEXT_CHARS)
        except RemoteTranscriptionError as exc:
            logger.warning("Transcrição remota falhou (%s)", exc.kind)
            raise service_unavailable_error() from None

    async def transcribe(self, data: bytes, user_id: uuid.UUID) -> TranscriptionOut:
        result = await self._transcribe(data, user_id)
        return TranscriptionOut(texto=result.text, duracao_segundos=result.duration_seconds)

    async def transcribe_and_gloss(self, data: bytes, user_id: uuid.UUID) -> SpeechGlossOut:
        mode = self.gloss.mode  # 503 antes de gastar o Whisper, se o modo não estiver disponível
        result = await self._transcribe(data, user_id)
        if not result.text:
            # Sem fala: não chama a glosa.
            return SpeechGlossOut(texto="", glosa="", tokens=[], modo=mode, duracao_segundos=result.duration_seconds)
        gloss = await self.gloss.translate_text(result.text)
        return SpeechGlossOut(
            texto=result.text,
            glosa=gloss.glosa,
            tokens=gloss.tokens,
            modo=gloss.modo,
            duracao_segundos=result.duration_seconds,
        )
