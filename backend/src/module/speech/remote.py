"""Transcrição pela API da Groq, o mesmo Whisper large-v3-turbo como serviço (docs/architecture.md).

Só é usada com `TRANSCRIPTION_PROVIDER=groq`. O padrão é o Whisper local.
- **Endereço:** fixo no código e sem redirecionamento (anti SSRF). Nada vindo da configuração ou do
  usuário entra na URL.
- **O que é enviado:** só os trechos com fala, recortados pelo VAD local, em WAV PCM mono de 16 kHz.
  Assim não sai nenhum metadado do arquivo original, e silêncio não gasta chamada nem vira frase
  inventada.
- **Resposta:** validada por schema e com tamanho limitado. Os segmentos passam pelo mesmo filtro do
  modo local (`keep_segment`).
- **Erros:** nunca levam a chave, o áudio nem o texto. O corpo de erro do provedor não é lido.
"""

import asyncio
import io
import wave
from typing import Any, Protocol

import httpx
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.module.speech.audio import SAMPLE_RATE
from src.module.speech.transcribe import SegmentStats, Transcription, clean_text, keep_segment

GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = "whisper-large-v3-turbo"
# Uma transcrição de até 2 minutos cabe com folga; acima disso é resposta anômala.
MAX_RESPONSE_BYTES = 1_048_576
MAX_SEGMENTS = 500


class RemoteTranscriptionError(Exception):
    """Falha na transcrição remota. `kind` é só para o log (timeout, rede, http_503, formato)."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class _Segment(BaseModel):
    # Resposta de terceiro: campos desconhecidos são ignorados, os usados são validados.
    model_config = ConfigDict(extra="ignore")
    text: str = Field(default="", max_length=20_000)
    no_speech_prob: float | None = Field(default=None, ge=0.0, le=1.0)
    avg_logprob: float | None = Field(default=None, le=0.0)


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str = Field(max_length=20_000)
    segments: list[_Segment] | None = Field(default=None, max_length=MAX_SEGMENTS)


def speech_only(audio: np.ndarray) -> np.ndarray:
    """Só os trechos com fala (VAD Silero, o mesmo do `vad_filter` local). Vazio se não houver fala."""
    from faster_whisper.vad import get_speech_timestamps

    chunks = [audio[part["start"] : part["end"]] for part in get_speech_timestamps(audio)]
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks)


def encode_wav(audio: np.ndarray) -> bytes:
    """PCM 16 bits, mono, 16 kHz."""
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(pcm.tobytes())
    return buffer.getvalue()


def parse_response(data: Any, duration_seconds: float, max_chars: int) -> Transcription:
    try:
        response = _Response.model_validate(data)
    except ValidationError:
        raise RemoteTranscriptionError("formato") from None
    if response.segments is None:
        return Transcription(text=clean_text(response.text, max_chars), duration_seconds=duration_seconds, segments=())
    texts: list[str] = []
    stats: list[SegmentStats] = []
    for segment in response.segments:
        no_speech = segment.no_speech_prob if segment.no_speech_prob is not None else 0.0
        logprob = segment.avg_logprob if segment.avg_logprob is not None else 0.0
        kept = keep_segment(no_speech, logprob)
        stats.append(SegmentStats(no_speech_prob=no_speech, avg_logprob=logprob, kept=kept))
        if kept and segment.text.strip():
            texts.append(segment.text.strip())
    return Transcription(
        text=clean_text(" ".join(texts), max_chars), duration_seconds=duration_seconds, segments=tuple(stats)
    )


class RemoteTranscriber(Protocol):
    async def transcribe(self, wav: bytes, duration_seconds: float, max_chars: int) -> Transcription: ...
    async def aclose(self) -> None: ...


class GroqTranscriber:
    def __init__(
        self, api_key: str, timeout_seconds: float, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._timeout = timeout_seconds
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            headers={"Authorization": f"Bearer {api_key}"},
            follow_redirects=False,
            transport=transport,
        )

    async def transcribe(self, wav: bytes, duration_seconds: float, max_chars: int) -> Transcription:
        form = {"model": GROQ_MODEL, "language": "pt", "response_format": "verbose_json", "temperature": "0"}
        files = {"file": ("audio.wav", wav, "audio/wav")}
        try:
            # Teto do tempo total (o timeout do httpx é por fase).
            response = await asyncio.wait_for(self._http.post(GROQ_URL, data=form, files=files), self._timeout)
        except (TimeoutError, httpx.TimeoutException):
            raise RemoteTranscriptionError("timeout") from None
        except httpx.HTTPError:
            raise RemoteTranscriptionError("rede") from None
        if response.status_code != 200:
            raise RemoteTranscriptionError(f"http_{response.status_code}")
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise RemoteTranscriptionError("formato")
        try:
            data = response.json()
        except ValueError:
            raise RemoteTranscriptionError("formato") from None
        return parse_response(data, duration_seconds, max_chars)

    async def aclose(self) -> None:
        await self._http.aclose()


def create_remote_transcriber(settings: Any) -> RemoteTranscriber | None:
    """Do lifespan. No modo local, não cria cliente nenhum."""
    if settings.TRANSCRIPTION_PROVIDER != "groq":
        return None
    return GroqTranscriber(settings.GROQ_API_KEY.get_secret_value(), settings.GROQ_TIMEOUT_SECONDS)
