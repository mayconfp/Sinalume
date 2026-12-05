"""speech/: áudio → texto e áudio → texto → glosa (ver docs/ai-and-translation.md).

Rotas com um Whisper falso (rápido e determinístico); a glosa é substituída por uma função que conta
as chamadas. No fim, os áudios de silêncio e ruído passam pelo Whisper real, se ele estiver baixado.
"""

import asyncio
import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from src.ml import registry
from src.ml.executor import InferenceExecutor
from src.ml.registry import ModelRegistry
from src.module.speech.audio import decode_limited, sniff_format
from src.module.speech.transcribe import transcribe_audio
from tests.audio_support import NOT_AUDIO, encoded_bytes, wav_bytes, wav_with_lying_header
from tests.conftest import make_client, requires_db

REAL_WHISPER = Path(__file__).resolve().parents[1] / "models" / "whisper-large-v3-turbo"
MAX_BYTES = 600_000
MAX_SECONDS = 5.0
SECRET_PHRASE = "minha senha secreta é girassol"


def segment(text_value: str, no_speech: float = 0.05, logprob: float = -0.2) -> SimpleNamespace:
    return SimpleNamespace(text=text_value, no_speech_prob=no_speech, avg_logprob=logprob)


class FakeWhisper:
    """Devolve os segmentos configurados. Com `gate`, segura a thread até o teste liberar."""

    def __init__(self, segments=None, gate: threading.Event | None = None) -> None:
        self.segments = [segment("Eu fui até o mercado.")] if segments is None else segments
        self.gate = gate
        self.started = threading.Event()
        self.calls: list[dict] = []

    def transcribe(self, audio, **kwargs):
        self.calls.append({"samples": audio.size, **kwargs})
        self.started.set()
        if self.gate is not None:
            self.gate.wait(10)
        return iter(self.segments), SimpleNamespace(duration=audio.size / 16_000)


@pytest.fixture
def auth_settings_overrides():
    return {
        "SPEECH_RATE_LIMIT": "1000/minute",
        "GLOSS_RATE_LIMIT": "1000/minute",
        "SPEECH_MAX_BYTES": MAX_BYTES,
        "SPEECH_MAX_SECONDS": MAX_SECONDS,
        "SPEECH_TIMEOUT_SECONDS": 10.0,
    }


@pytest.fixture
def whisper():
    return FakeWhisper()


@pytest.fixture
def gloss_calls(monkeypatch):
    """Substitui a tradução: a glosa real tem os próprios testes (test_gloss_flow.py)."""
    calls: list[str] = []

    def fake_translate(_models, text_value, _mode):
        calls.append(text_value)
        return ["PASSADO", "EU", "IR", "ATÉ", "MERCADO", "[PONTO]"]

    monkeypatch.setattr("src.module.gloss.service.translate_sync", fake_translate)
    return calls


@pytest.fixture
async def speech_app(auth_app, whisper, gloss_calls):
    auth_app.state.models = ModelRegistry(whisper=whisper, translator=None, neural_enabled=False, bundle_index={})
    return auth_app


@pytest.fixture
async def speech_client(speech_app):
    from tests.auth_support import active_user

    async with make_client(speech_app) as http:
        http.email = await active_user(http, speech_app)
        yield http


async def post_audio(client, data, path="/speech/transcribe", content_type="audio/wav", chunked=False):
    from tests.auth_support import csrf

    headers = {**csrf(client), "Content-Type": content_type}
    if chunked:

        async def stream():
            for start in range(0, len(data), 64_000):
                yield data[start : start + 64_000]

        return await client.post(path, content=stream(), headers=headers)
    return await client.post(path, content=data, headers=headers)


# --- fluxo feliz ---------------------------------------------------------------------------------


@requires_db
@pytest.mark.parametrize(
    ("fmt", "content_type"),
    [("wav", "audio/wav"), ("mp3", "audio/mpeg"), ("webm", "audio/webm"), ("ogg", "audio/ogg"), ("mp4", "audio/mp4")],
)
async def test_transcreve_cada_formato(speech_client, whisper, fmt, content_type):
    data = wav_bytes(1.0) if fmt == "wav" else encoded_bytes(fmt, 1.0)
    response = await post_audio(speech_client, data, content_type=content_type)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"texto", "duracao_segundos"}
    assert body["texto"] == "Eu fui até o mercado."
    assert 0.9 <= body["duracao_segundos"] <= 1.1
    assert response.headers["Cache-Control"] == "no-store"
    call = whisper.calls[-1]
    assert call["language"] == "pt" and call["vad_filter"] is True
    assert call["condition_on_previous_text"] is False
    assert call["beam_size"] == 5


@requires_db
async def test_rota_encadeada_devolve_texto_e_glosa(speech_client, gloss_calls):
    response = await post_audio(speech_client, encoded_bytes("webm", 1.0), path="/speech/gloss", content_type="audio/webm")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "texto": "Eu fui até o mercado.",
        "glosa": "PASSADO EU IR ATÉ MERCADO [PONTO]",
        "tokens": ["PASSADO", "EU", "IR", "ATÉ", "MERCADO", "[PONTO]"],
        "modo": "regras",
        "duracao_segundos": pytest.approx(1.0, abs=0.1),
    }
    assert gloss_calls == ["Eu fui até o mercado."]


# --- sem fala ------------------------------------------------------------------------------------


@requires_db
@pytest.mark.parametrize("kind", ["silence", "noise"])
async def test_sem_fala_devolve_texto_vazio_e_nao_chama_a_glosa(speech_client, whisper, gloss_calls, kind):
    whisper.segments = []  # o que o VAD do faster-whisper faz sem fala
    for path in ("/speech/transcribe", "/speech/gloss"):
        response = await post_audio(speech_client, wav_bytes(1.0, kind=kind), path=path)
        assert response.status_code == 200
        assert response.json()["texto"] == ""
    assert response.json()["glosa"] == "" and response.json()["tokens"] == []
    assert gloss_calls == []


@requires_db
async def test_segmento_alucinado_e_descartado(speech_client, whisper, gloss_calls):
    whisper.segments = [segment("Legendas pela comunidade Amara.org", no_speech=0.92, logprob=-1.4)]
    response = await post_audio(speech_client, wav_bytes(1.0, kind="noise"), path="/speech/gloss")
    assert response.json()["texto"] == "" and response.json()["tokens"] == []
    assert gloss_calls == []


def test_so_descarta_quando_os_dois_limites_indicam_sem_fala():
    fake = FakeWhisper(
        [
            segment("fica", no_speech=0.9, logprob=-0.3),  # confiante: fica
            segment("também fica", no_speech=0.2, logprob=-1.5),  # tem fala: fica
            segment("sai", no_speech=0.7, logprob=-1.2),  # os dois: sai
        ]
    )
    import numpy as np

    result = transcribe_audio(fake, np.zeros(16_000, dtype=np.float32), max_chars=100)
    assert result.text == "fica também fica"
    assert [item.kept for item in result.segments] == [True, True, False]


def test_texto_sem_controle_e_com_limite():
    import numpy as np

    fake = FakeWhisper([segment("olá\x00 mundo\x1b[31m"), segment("x" * 500)])
    result = transcribe_audio(fake, np.zeros(16_000, dtype=np.float32), max_chars=120)
    assert "\x00" not in result.text and "\x1b" not in result.text
    assert len(result.text) == 120


# --- autenticação --------------------------------------------------------------------------------


@requires_db
async def test_sem_sessao_401_e_sem_csrf_403(speech_app, whisper):
    async with make_client(speech_app) as anonymous:
        for path in ("/speech/transcribe", "/speech/gloss"):
            response = await anonymous.post(path, content=wav_bytes(0.5), headers={"Content-Type": "audio/wav"})
            assert response.status_code == 401
    async with make_client(speech_app) as http:
        from tests.auth_support import active_user

        await active_user(http, speech_app)
        response = await http.post("/speech/transcribe", content=wav_bytes(0.5), headers={"Content-Type": "audio/wav"})
        assert response.status_code == 403
    assert whisper.calls == []


@requires_db
async def test_conta_desativada_401(speech_client, speech_app, owner_engine, whisper):
    from tests.auth_support import user_id_of

    user_id = await user_id_of(owner_engine, speech_app, speech_client.email)
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'DISABLED' WHERE id = :id"), {"id": user_id})
    assert (await post_audio(speech_client, wav_bytes(0.5))).status_code == 401
    assert whisper.calls == []


# --- validação do áudio --------------------------------------------------------------------------


@requires_db
async def test_vazio_400(speech_client):
    assert (await post_audio(speech_client, b"")).status_code == 400


@requires_db
@pytest.mark.parametrize("chunked", [False, True])
async def test_acima_do_limite_413(speech_client, whisper, chunked):
    data = wav_bytes(1.0) + b"\x00" * MAX_BYTES
    response = await post_audio(speech_client, data, chunked=chunked)
    assert response.status_code == 413
    assert whisper.calls == []


@requires_db
async def test_limite_maior_vale_so_para_as_rotas_de_audio(speech_client):
    from tests.auth_support import csrf

    # MAX_BODY_BYTES dos testes é 4096; o JSON da glosa continua com ele.
    response = await speech_client.post("/gloss/translate", json={"texto": "a" * 5_000}, headers=csrf(speech_client))
    assert response.status_code == 413


@requires_db
@pytest.mark.parametrize("name", sorted(NOT_AUDIO))
async def test_magic_bytes_errados_415(speech_client, whisper, name):
    response = await post_audio(speech_client, NOT_AUDIO[name], content_type="audio/wav")
    assert response.status_code == 415
    assert whisper.calls == []


@requires_db
async def test_cabecalho_wav_com_lixo_400_sem_detalhe(speech_client, whisper):
    import os

    data = b"RIFF\x00\x10\x00\x00WAVE" + os.urandom(4_000)
    response = await post_audio(speech_client, data)
    assert response.status_code == 400
    assert response.json() == {"detail": "Áudio inválido"}
    assert whisper.calls == []


@requires_db
async def test_mais_longo_que_o_limite_400(speech_client, whisper):
    response = await post_audio(speech_client, wav_bytes(MAX_SECONDS + 1))
    assert response.status_code == 400
    assert whisper.calls == []


@requires_db
async def test_cabecalho_com_duracao_falsa_400_pela_duracao_real(speech_client, whisper):
    response = await post_audio(speech_client, wav_with_lying_header(MAX_SECONDS + 1))
    assert response.status_code == 400
    assert whisper.calls == []


def test_formato_decide_pelos_magic_bytes_e_o_conteiner_precisa_bater():
    from src.module.speech.audio import InvalidAudio

    mp3 = encoded_bytes("mp3", 0.5)
    assert sniff_format(mp3) == "mp3"
    with pytest.raises(InvalidAudio):
        decode_limited(mp3, "wav", MAX_SECONDS)  # magic diz mp3, quem chega como wav não passa


# --- concorrência, timeout e rate limit ----------------------------------------------------------


@requires_db
async def test_executor_cheio_503(speech_client, speech_app):
    gate = threading.Event()
    busy = FakeWhisper(gate=gate)
    speech_app.state.models = ModelRegistry(whisper=busy, translator=None, neural_enabled=False, bundle_index={})
    old_executor = speech_app.state.ml_executor
    speech_app.state.ml_executor = InferenceExecutor(max_workers=1)
    try:
        first = asyncio.create_task(post_audio(speech_client, wav_bytes(0.5)))
        assert await asyncio.to_thread(busy.started.wait, 5)
        second = await post_audio(speech_client, wav_bytes(0.5))
        assert second.status_code == 503
        assert second.json() == {"detail": "Serviço ocupado, tente de novo"}
        gate.set()
        assert (await first).status_code == 200
    finally:
        gate.set()
        speech_app.state.ml_executor.shutdown()
        speech_app.state.ml_executor = old_executor


@requires_db
async def test_timeout_503(speech_client, speech_app):
    gate = threading.Event()
    stuck = FakeWhisper(gate=gate)
    speech_app.state.models = ModelRegistry(whisper=stuck, translator=None, neural_enabled=False, bundle_index={})
    speech_app.state.settings = speech_app.state.settings.model_copy(update={"SPEECH_TIMEOUT_SECONDS": 1.0})
    try:
        response = await post_audio(speech_client, wav_bytes(0.5))
        assert response.status_code == 503
    finally:
        gate.set()


@requires_db
async def test_rate_limit_compartilhado_entre_as_rotas_de_audio(speech_client, speech_app):
    speech_app.state.settings = speech_app.state.settings.model_copy(update={"SPEECH_RATE_LIMIT": "2/minute"})
    assert (await post_audio(speech_client, wav_bytes(0.5))).status_code == 200
    assert (await post_audio(speech_client, wav_bytes(0.5), path="/speech/gloss")).status_code == 200
    blocked = await post_audio(speech_client, wav_bytes(0.5))
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1


# --- privacidade ---------------------------------------------------------------------------------


@requires_db
async def test_log_nao_tem_o_texto_transcrito(speech_client, whisper, caplog):
    caplog.set_level(logging.DEBUG)
    whisper.segments = [segment(SECRET_PHRASE)]
    response = await post_audio(speech_client, wav_bytes(1.0), path="/speech/gloss")
    assert response.status_code == 200
    assert "girassol" not in caplog.text.lower()
    assert any("Transcrição:" in record.getMessage() for record in caplog.records)


# --- Whisper real: silêncio e ruído não podem virar texto ----------------------------------------


@pytest.fixture(scope="module")
def real_whisper():
    if not REAL_WHISPER.is_dir():
        pytest.skip("Whisper real não baixado (scripts/fetch_models.py)")
    registry._verify(REAL_WHISPER, registry.WHISPER_MANIFEST, "Whisper")
    return registry._create_whisper(REAL_WHISPER)


@pytest.mark.parametrize("kind", ["silence", "noise"])
def test_whisper_real_nao_alucina_em_silencio_nem_ruido(real_whisper, kind):
    audio = decode_limited(wav_bytes(5.0, kind=kind), "wav", 30.0)
    result = transcribe_audio(real_whisper, audio, max_chars=2_000)
    stats = [(round(s.no_speech_prob, 3), round(s.avg_logprob, 3), s.kept) for s in result.segments]
    assert result.text == "", f"{kind}: texto {result.text!r}; segmentos (no_speech_prob, avg_logprob, mantido): {stats}"
