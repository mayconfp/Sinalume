"""Transcrição pela Groq (docs/architecture.md), sem rede: httpx.MockTransport.

Cobre o endereço fixo, o que é enviado, a resposta de terceiro validada, as falhas sem detalhe, o
silêncio que não gasta chamada, a configuração (chave obrigatória e nunca mostrada) e o Whisper local
que não é carregado no modo remoto.
"""

import io
import json
import logging
import wave

import httpx
import numpy as np
import pytest

from src.core.config import ConfigError, validate_critical_secrets
from src.ml.registry import ModelRegistry
from src.module.speech import remote
from src.module.speech.remote import (
    GROQ_MODEL,
    GROQ_URL,
    MAX_RESPONSE_BYTES,
    GroqTranscriber,
    RemoteTranscriptionError,
    create_remote_transcriber,
    encode_wav,
    parse_response,
    speech_only,
)
from tests.audio_support import wav_bytes
from tests.conftest import make_client, make_settings, requires_db

FAKE_KEY = "gsk_" + "k" * 40
SECRET_PHRASE = "minha senha secreta é girassol"


class FakeGroq:
    """Responde como a Groq e guarda as requisições recebidas."""

    def __init__(self, status: int = 200, body: object | None = None, raw: bytes | None = None) -> None:
        self.status = status
        self.body = {"text": "Bom dia.", "segments": [{"text": "Bom dia.", "no_speech_prob": 0.01, "avg_logprob": -0.1}]}
        if body is not None:
            self.body = body
        self.raw = raw
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raw is not None:
            return httpx.Response(self.status, content=self.raw)
        if self.status in (301, 302, 307):
            return httpx.Response(self.status, headers={"Location": "http://169.254.169.254/"})
        return httpx.Response(self.status, json=self.body)

    def client(self, timeout: float = 5.0) -> GroqTranscriber:
        return GroqTranscriber(FAKE_KEY, timeout, transport=httpx.MockTransport(self.handler))


def wav_of(seconds: float) -> bytes:
    return encode_wav(np.zeros(int(seconds * 16_000), dtype=np.float32))


# --- cliente ----------------------------------------------------------------------------------------


async def test_envia_so_para_o_endereco_fixo_com_o_modelo_e_o_wav():
    provider = FakeGroq()
    client = provider.client()
    try:
        result = await client.transcribe(wav_of(1.0), 1.0, 2_000)
    finally:
        await client.aclose()
    assert result.text == "Bom dia."
    request = provider.requests[0]
    assert str(request.url) == GROQ_URL and request.method == "POST"
    assert request.headers["Authorization"] == f"Bearer {FAKE_KEY}"
    body = request.content
    assert GROQ_MODEL.encode() in body and b'name="language"' in body and b"verbose_json" in body
    assert b"RIFF" in body and b"WAVE" in body


@pytest.mark.parametrize(("status", "kind"), [(500, "http_500"), (401, "http_401"), (429, "http_429"), (307, "http_307")])
async def test_erro_do_provedor_vira_erro_generico_sem_seguir_redirecionamento(status, kind):
    provider = FakeGroq(status=status, body={"error": {"message": FAKE_KEY}})
    client = provider.client()
    try:
        with pytest.raises(RemoteTranscriptionError) as exc:
            await client.transcribe(wav_of(1.0), 1.0, 2_000)
    finally:
        await client.aclose()
    assert exc.value.kind == kind
    assert len(provider.requests) == 1  # o redirecionamento (para metadados da nuvem) não é seguido
    assert FAKE_KEY not in str(exc.value)


@pytest.mark.parametrize(
    "raw", [b"<html>nao e json</html>", b"x" * (MAX_RESPONSE_BYTES + 1), json.dumps({"segments": []}).encode()]
)
async def test_resposta_invalida_ou_grande_demais_e_recusada(raw):
    provider = FakeGroq(raw=raw)
    client = provider.client()
    try:
        with pytest.raises(RemoteTranscriptionError) as exc:
            await client.transcribe(wav_of(1.0), 1.0, 2_000)
    finally:
        await client.aclose()
    assert exc.value.kind == "formato"


async def test_timeout_vira_erro_de_timeout():
    def slow(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lento")

    client = GroqTranscriber(FAKE_KEY, 1.0, transport=httpx.MockTransport(slow))
    try:
        with pytest.raises(RemoteTranscriptionError) as exc:
            await client.transcribe(wav_of(1.0), 1.0, 2_000)
    finally:
        await client.aclose()
    assert exc.value.kind == "timeout"


# --- resposta ---------------------------------------------------------------------------------------


def test_segmento_de_frase_inventada_e_descartado():
    data = {
        "text": "Bom dia. Legendas pela comunidade.",
        "segments": [
            {"text": "Bom dia.", "no_speech_prob": 0.02, "avg_logprob": -0.2},
            {"text": "Legendas pela comunidade.", "no_speech_prob": 0.9, "avg_logprob": -1.5},
        ],
    }
    result = parse_response(data, 2.0, 2_000)
    assert result.text == "Bom dia."
    assert [segment.kept for segment in result.segments] == [True, False]


def test_sem_segmentos_usa_o_texto_limpo_e_cortado():
    result = parse_response({"text": "  oi\x00  tudo\nbem  ", "x_groq": {"id": "req"}}, 1.0, 7)
    assert result.text == "oi tudo"


@pytest.mark.parametrize(
    "data",
    [
        {"text": 5},
        {"text": "x" * 20_001},
        {"text": "ok", "segments": [{"text": "ok", "no_speech_prob": 7}]},
        {"text": "ok", "segments": [{"text": "ok"}] * 501},
        ["nao", "e", "objeto"],
    ],
)
def test_resposta_fora_do_formato_e_recusada(data):
    with pytest.raises(RemoteTranscriptionError):
        parse_response(data, 1.0, 2_000)


def test_wav_enviado_e_pcm_mono_16k_e_silencio_nao_tem_fala():
    audio = np.linspace(-2.0, 2.0, 16_000, dtype=np.float32)  # fora de [-1, 1]: cortado, sem estouro
    with wave.open(io.BytesIO(encode_wav(audio))) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) == (1, 2, 16_000, 16_000)
    assert speech_only(np.zeros(32_000, dtype=np.float32)).size == 0


# --- configuração -----------------------------------------------------------------------------------


def test_local_e_o_padrao_e_nao_cria_cliente():
    settings = make_settings()
    assert settings.TRANSCRIPTION_PROVIDER == "local"
    assert create_remote_transcriber(settings) is None


def test_groq_sem_chave_nao_sobe_e_nao_mostra_a_chave():
    settings = make_settings(TRANSCRIPTION_PROVIDER="groq", GROQ_API_KEY="curta demais")
    with pytest.raises(ConfigError) as exc:
        validate_critical_secrets(settings)
    assert "GROQ_API_KEY" in str(exc.value) and "curta" not in str(exc.value)


async def test_groq_com_chave_cria_o_cliente():
    client = create_remote_transcriber(make_settings(TRANSCRIPTION_PROVIDER="groq", GROQ_API_KEY=FAKE_KEY))
    assert isinstance(client, GroqTranscriber)
    await client.aclose()


def test_provedor_desconhecido_e_recusado():
    from pydantic import ValidationError

    for name in ("openai", "GROQ", "http://evil"):
        with pytest.raises(ValidationError):
            make_settings(TRANSCRIPTION_PROVIDER=name)


def test_modo_remoto_nao_carrega_o_whisper_local(monkeypatch):
    from src.ml import registry

    def explode(_model_dir):
        raise AssertionError("o Whisper local não deveria ser carregado")

    monkeypatch.setattr(registry, "_create_whisper", explode)
    monkeypatch.setattr(registry, "_verify", lambda *_args: None)
    monkeypatch.setattr(registry, "_create_translator", lambda: object())
    monkeypatch.setattr(registry, "load_bundle_index", lambda: {})
    monkeypatch.setattr(registry, "_create_signs", lambda _model_dir: object())
    models = registry.load_models(make_settings(TRANSCRIPTION_PROVIDER="groq", GROQ_API_KEY=FAKE_KEY))
    assert models.whisper is None


# --- rota ------------------------------------------------------------------------------------------


@pytest.fixture
def auth_settings_overrides():
    return {
        "SPEECH_RATE_LIMIT": "1000/minute",
        "TRANSCRIPTION_PROVIDER": "groq",
        "GROQ_API_KEY": FAKE_KEY,
        "SPEECH_MAX_SECONDS": 5.0,
    }


class LocalWhisperMustNotRun:
    def transcribe(self, *_args, **_kwargs):
        raise AssertionError("o Whisper local não deveria rodar no modo groq")


@pytest.fixture
def provider():
    return FakeGroq(body={"text": SECRET_PHRASE, "segments": [{"text": SECRET_PHRASE, "no_speech_prob": 0.0, "avg_logprob": -0.1}]})


@pytest.fixture
def has_speech(monkeypatch):
    """O tom de teste não é fala para o VAD; aqui o recorte devolve o áudio inteiro (o VAD real tem teste acima)."""
    monkeypatch.setattr(remote, "speech_only", lambda audio: audio)
    monkeypatch.setattr("src.module.speech.service.speech_only", lambda audio: audio)


@pytest.fixture
async def remote_client(auth_app, provider):
    from tests.auth_support import active_user

    auth_app.state.models = ModelRegistry(
        whisper=LocalWhisperMustNotRun(), translator=None, neural_enabled=False, bundle_index={}
    )
    created = auth_app.state.transcriber
    if created is not None:
        await created.aclose()
    auth_app.state.transcriber = provider.client()
    async with make_client(auth_app) as http:
        await active_user(http, auth_app)
        yield http


async def post_audio(client, data):
    from tests.auth_support import csrf

    return await client.post("/speech/transcribe", content=data, headers={**csrf(client), "Content-Type": "audio/wav"})


@requires_db
async def test_rota_transcreve_pela_groq_sem_o_texto_no_log(remote_client, provider, has_speech, caplog):
    caplog.set_level(logging.DEBUG)
    response = await post_audio(remote_client, wav_bytes(1.0))
    assert response.status_code == 200, response.text
    assert response.json()["texto"] == SECRET_PHRASE
    assert len(provider.requests) == 1
    assert "girassol" not in caplog.text and FAKE_KEY not in caplog.text


@requires_db
async def test_silencio_nao_chama_a_groq(remote_client, provider, monkeypatch):
    monkeypatch.setattr("src.module.speech.service.speech_only", lambda audio: audio[:0])
    response = await post_audio(remote_client, wav_bytes(1.0))
    assert response.status_code == 200, response.text
    assert response.json()["texto"] == ""
    assert provider.requests == []


@requires_db
async def test_falha_da_groq_vira_503_padrao(remote_client, provider, has_speech, caplog):
    provider.status = 500
    provider.body = {"error": {"message": f"eco: {SECRET_PHRASE}"}}
    response = await post_audio(remote_client, wav_bytes(1.0))
    assert response.status_code == 503
    assert "girassol" not in response.text and "girassol" not in caplog.text
    assert "http_500" in caplog.text


@requires_db
async def test_audio_invalido_ou_longo_e_recusado_antes_de_chamar_a_groq(remote_client, provider):
    assert (await post_audio(remote_client, b"RIFF" + b"\x00" * 4 + b"WAVE" + b"lixo" * 100)).status_code == 400
    assert (await post_audio(remote_client, wav_bytes(6.0))).status_code == 400
    assert provider.requests == []
