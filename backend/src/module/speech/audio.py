"""Validação e decodificação do áudio, só em memória (ver docs/ai-and-translation.md).

Camadas: tamanho (BodyLimitMiddleware + aqui), magic bytes, contêiner reconhecido pelo PyAV e
duração medida nas amostras decodificadas (o cabeçalho pode mentir). A decodificação para assim que
passa do limite, então um arquivo pequeno não vira minutos de áudio na memória.
"""

import io
from typing import Literal

import numpy as np

AudioFormat = Literal["wav", "mp3", "mp4", "ogg", "webm"]

SAMPLE_RATE = 16_000  # o que o Whisper espera
MAGIC_HEAD_BYTES = 12
EBML_MAGIC = b"\x1a\x45\xdf\xa3"  # Matroska/WebM, o que o MediaRecorder do navegador grava

# Nomes de demuxer do PyAV aceitos para cada formato detectado pelos magic bytes.
CONTAINERS: dict[AudioFormat, frozenset[str]] = {
    "wav": frozenset({"wav"}),
    "mp3": frozenset({"mp3"}),
    "mp4": frozenset({"mov,mp4,m4a,3gp,3g2,mj2"}),
    "ogg": frozenset({"ogg"}),
    "webm": frozenset({"matroska,webm"}),
}


class InvalidAudio(ValueError):
    """Áudio que não pôde ser decodificado. A mensagem é sempre genérica."""


class AudioTooLong(ValueError):
    pass


def sniff_format(data: bytes) -> AudioFormat | None:
    head = data[:MAGIC_HEAD_BYTES]
    if len(head) < MAGIC_HEAD_BYTES:
        return None
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:4] == EBML_MAGIC:
        return "webm"
    if head[:3] == b"ID3" or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mp3"
    return None


def decode_limited(data: bytes, audio_format: AudioFormat, max_seconds: float) -> np.ndarray:
    """PCM float32 mono a 16 kHz. Levanta InvalidAudio ou AudioTooLong."""
    import av

    max_samples = int(max_seconds * SAMPLE_RATE)
    chunks: list[np.ndarray] = []
    total = 0
    try:
        with av.open(io.BytesIO(data), mode="r", metadata_errors="ignore") as container:
            if container.format.name not in CONTAINERS[audio_format] or not container.streams.audio:
                raise InvalidAudio()
            resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                for resampled in resampler.resample(frame):
                    array = resampled.to_ndarray().reshape(-1)
                    total += array.size
                    if total > max_samples:
                        raise AudioTooLong()
                    chunks.append(array)
            for resampled in resampler.resample(None):
                array = resampled.to_ndarray().reshape(-1)
                total += array.size
                if total > max_samples:
                    raise AudioTooLong()
                chunks.append(array)
    except (InvalidAudio, AudioTooLong):
        raise
    except Exception:  # noqa: BLE001 - qualquer falha do PyAV/FFmpeg vira "áudio inválido", sem detalhe
        raise InvalidAudio() from None
    if total == 0:
        raise InvalidAudio()
    return np.concatenate(chunks).astype(np.float32, copy=False)
