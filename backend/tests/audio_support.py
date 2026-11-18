"""Áudio gerado em memória para os testes (nenhuma gravação de voz no repositório)."""

import io
import math
import random
import struct
import wave
from typing import Literal

Kind = Literal["tone", "silence", "noise"]


def pcm_samples(seconds: float, rate: int, kind: Kind, seed: int = 7) -> list[int]:
    count = int(seconds * rate)
    if kind == "silence":
        return [0] * count
    if kind == "noise":
        rng = random.Random(seed)
        return [int(rng.uniform(-1, 1) * 12_000) for _ in range(count)]
    return [int(math.sin(2 * math.pi * 440 * i / rate) * 12_000) for i in range(count)]


def wav_bytes(seconds: float = 1.0, rate: int = 16_000, channels: int = 1, kind: Kind = "tone") -> bytes:
    samples = pcm_samples(seconds, rate, kind)
    frames = struct.pack(f"<{len(samples)}h", *samples)
    if channels == 2:
        frames = b"".join(frames[i : i + 2] * 2 for i in range(0, len(frames), 2))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(frames)
    return buffer.getvalue()


def wav_with_lying_header(seconds: float) -> bytes:
    """WAV com os tamanhos do cabeçalho trocados por 0xFFFFFFFF ("desconhecido", como fazem gravadores
    em streaming): a duração real só aparece decodificando."""
    data = bytearray(wav_bytes(seconds))
    data[4:8] = struct.pack("<I", 0xFFFFFFFF)
    data_pos = data.find(b"data")
    data[data_pos + 4 : data_pos + 8] = struct.pack("<I", 0xFFFFFFFF)
    return bytes(data)


def encoded_bytes(fmt: Literal["mp3", "webm", "ogg", "mp4"], seconds: float = 1.0, kind: Kind = "tone") -> bytes:
    """Codifica com o PyAV (o mesmo FFmpeg da decodificação)."""
    import av
    import numpy as np

    codec, rate, container_format = {
        "mp3": ("libmp3lame", 44_100, "mp3"),
        "webm": ("libopus", 48_000, "webm"),
        "ogg": ("libopus", 48_000, "ogg"),
        "mp4": ("aac", 44_100, "mp4"),
    }[fmt]
    samples = np.array(pcm_samples(seconds, rate, kind), dtype=np.int16).reshape(1, -1)
    buffer = io.BytesIO()
    with av.open(buffer, mode="w", format=container_format) as container:
        stream = container.add_stream(codec, rate=rate)
        stream.layout = "mono"
        frame_size = 960 if codec == "libopus" else 1152 if codec == "libmp3lame" else 1024
        for start in range(0, samples.shape[1], frame_size):
            chunk = samples[:, start : start + frame_size]
            frame = av.AudioFrame.from_ndarray(chunk, format="s16", layout="mono")
            frame.sample_rate = rate
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return buffer.getvalue()


NOT_AUDIO = {
    "png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 64,
    "pdf": b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + b"0" * 64,
    "texto": "olá, isto não é áudio nenhum".encode() * 4,
    "exe": b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff" + b"\x00" * 64,
    "html": b"<html><script>alert(1)</script></html>" * 2,
}
