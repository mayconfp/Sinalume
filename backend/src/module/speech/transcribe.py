"""Transcrição com o faster-whisper (modelo do ml/registry), sem "alucinação" em silêncio e ruído.

- `vad_filter=True`: sem fala detectada, o Whisper nem decodifica e o texto sai vazio.
- Segunda barreira, como no próprio Whisper: segmento com `no_speech_prob` alto **e** `avg_logprob`
  baixo é descartado (é o padrão das frases inventadas, como "Legendas pela comunidade Amara.org").
"""

import unicodedata
from dataclasses import dataclass
from typing import Any

import numpy as np

from src.module.speech.audio import SAMPLE_RATE

NO_SPEECH_THRESHOLD = 0.6
LOGPROB_THRESHOLD = -1.0


@dataclass(frozen=True)
class SegmentStats:
    no_speech_prob: float
    avg_logprob: float
    kept: bool


@dataclass(frozen=True)
class Transcription:
    text: str
    duration_seconds: float
    # Só números, para diagnóstico nos testes; nunca o texto.
    segments: tuple[SegmentStats, ...]


def clean_text(text: str, max_chars: int) -> str:
    text = unicodedata.normalize("NFC", text)
    text = "".join(char for char in text if unicodedata.category(char) != "Cc")
    return " ".join(text.split())[:max_chars]


def transcribe_audio(whisper: Any, audio: np.ndarray, max_chars: int) -> Transcription:
    segments, _info = whisper.transcribe(
        audio,
        language="pt",
        beam_size=1,
        vad_filter=True,
        condition_on_previous_text=False,
        without_timestamps=True,
    )
    texts: list[str] = []
    stats: list[SegmentStats] = []
    for segment in segments:
        no_speech = float(segment.no_speech_prob)
        logprob = float(segment.avg_logprob)
        kept = not (no_speech > NO_SPEECH_THRESHOLD and logprob < LOGPROB_THRESHOLD)
        stats.append(SegmentStats(no_speech_prob=no_speech, avg_logprob=logprob, kept=kept))
        if kept and segment.text.strip():
            texts.append(segment.text.strip())
    return Transcription(
        text=clean_text(" ".join(texts), max_chars),
        duration_seconds=round(audio.size / SAMPLE_RATE, 2),
        segments=tuple(stats),
    )
