"""tts/: frase → voz (docs/architecture.md).

As rotas usam uma voz falsa (rápida e determinística). No fim, a voz real do Piper sintetiza uma frase,
se ela estiver baixada (`python -m scripts.fetch_models --only piper`).
"""

import asyncio
import io
import logging
import threading
import wave
from pathlib import Path

import pytest

from src.ml import registry, safe_load
from src.ml.executor import InferenceExecutor
from src.ml.registry import ModelRegistry
from src.module.tts.service import sintetizar, texto_valido
from tests.conftest import make_client, requires_db

REAL_VOICE = Path(__file__).resolve().parents[1] / "models" / "piper-pt_BR-faber-medium"
FRASE = "Bom dia, tudo bem?"
SEGREDO = "girassol amarelo"


class FakeVoz:
    """Escreve 0,1 s de silêncio a 22.050 Hz. Com `gate`, segura a thread até o teste liberar."""

    def __init__(self, gate: threading.Event | None = None) -> None:
        self.gate = gate
        self.started = threading.Event()
        self.textos: list[str] = []

    def synthesize_wav(self, texto, wav_file):
        self.textos.append(texto)
        self.started.set()
        if self.gate is not None:
            self.gate.wait(10)
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(22_050)
        wav_file.writeframes(b"\0\0" * 2_205)


@pytest.fixture
def auth_settings_overrides():
    return {"TTS_RATE_LIMIT": "1000/minute", "TTS_MAX_CHARS": 60}


@pytest.fixture
def voz():
    return FakeVoz()


@pytest.fixture
async def tts_app(auth_app, voz):
    auth_app.state.models = ModelRegistry(whisper=None, translator=None, neural_enabled=False, bundle_index={}, tts=voz)
    return auth_app


@pytest.fixture
async def tts_client(tts_app):
    from tests.auth_support import active_user

    async with make_client(tts_app) as http:
        await active_user(http, tts_app)
        yield http


async def falar(client, corpo, com_csrf=True):
    from tests.auth_support import csrf

    return await client.post("/tts/speak", json=corpo, headers=csrf(client) if com_csrf else {})


# --- alfabeto ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("  Você está bem?  ", "Você está bem?"),
        ("Custa R$ 10,50 (dez reais).", "Custa R$ 10,50 (dez reais)."),
        ('Ele disse: "oi"', 'Ele disse: "oi"'),
        ("Voce\u0302", "Você"),  # NFD vira NFC
    ],
)
def test_texto_valido_aceita_frase_comum(entrada, esperado):
    assert texto_valido(entrada, 60) == esperado


@pytest.mark.parametrize(
    "entrada",
    [
        "[[ b ˈo ʊ ]]",  # fonemas crus do Piper
        "<speak>oi</speak>",
        "oi\x00tudo",
        "linha um\nlinha dois",
        "oi\u202etudo",  # controle bidi
        "olá 😀",
        "...",
        "   ",
        "a" * 61,
        "x{y}z",
        "oi\\n",
    ],
)
def test_texto_valido_recusa_fora_do_alfabeto(entrada):
    assert texto_valido(entrada, 60) is None


# --- rota ----------------------------------------------------------------------------------------


@requires_db
async def test_devolve_wav_em_memoria(tts_client, voz):
    response = await falar(tts_client, {"texto": f"  {FRASE} "})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    with wave.open(io.BytesIO(response.content)) as wav:
        assert (wav.getnchannels(), wav.getframerate(), wav.getnframes()) == (1, 22_050, 2_205)
    assert voz.textos == [FRASE]


@requires_db
async def test_exige_sessao_e_csrf(tts_app, tts_client, voz):
    assert (await falar(tts_client, {"texto": FRASE}, com_csrf=False)).status_code == 403
    async with make_client(tts_app) as anonimo:
        assert (await anonimo.post("/tts/speak", json={"texto": FRASE})).status_code in (401, 403)
    assert voz.textos == []


@requires_db
@pytest.mark.parametrize(
    ("corpo", "codigo"),
    [
        ({"texto": "[[ ˈɔ i ]]"}, 400),
        ({"texto": "<script>alert(1)</script>"}, 400),
        ({"texto": "oi\u0000"}, 400),
        ({"texto": "a" * 61}, 400),  # acima do TTS_MAX_CHARS
        ({"texto": "a" * 1_001}, 422),  # acima do teto do schema
        ({"texto": ""}, 422),
        ({"texto": 123}, 422),
        ({"texto": FRASE, "voz": "outra"}, 422),  # campo a mais (anti mass assignment)
        ({}, 422),
    ],
)
async def test_entrada_maliciosa_nao_chega_a_voz(tts_client, voz, corpo, codigo):
    response = await falar(tts_client, corpo)
    assert response.status_code == codigo, response.text
    assert voz.textos == []
    assert "Traceback" not in response.text


@requires_db
async def test_voz_desligada_503(tts_client, tts_app, voz):
    tts_app.state.settings = tts_app.state.settings.model_copy(update={"TTS_ENABLED": False})
    assert (await falar(tts_client, {"texto": FRASE})).status_code == 503
    tts_app.state.models = ModelRegistry(whisper=None, translator=None, neural_enabled=False, bundle_index={})
    tts_app.state.settings = tts_app.state.settings.model_copy(update={"TTS_ENABLED": True})
    assert (await falar(tts_client, {"texto": FRASE})).status_code == 503
    assert voz.textos == []


@requires_db
async def test_rate_limit_por_usuario(tts_client, tts_app):
    tts_app.state.settings = tts_app.state.settings.model_copy(update={"TTS_RATE_LIMIT": "2/minute"})
    codigos = [(await falar(tts_client, {"texto": FRASE})).status_code for _ in range(3)]
    assert codigos == [200, 200, 429]


@requires_db
async def test_executor_cheio_503(tts_client, tts_app):
    gate = threading.Event()
    presa = FakeVoz(gate=gate)
    tts_app.state.models = ModelRegistry(whisper=None, translator=None, neural_enabled=False, bundle_index={}, tts=presa)
    antigo = tts_app.state.ml_executor
    tts_app.state.ml_executor = InferenceExecutor(max_workers=1)
    try:
        primeira = asyncio.create_task(falar(tts_client, {"texto": FRASE}))
        assert await asyncio.to_thread(presa.started.wait, 5)
        segunda = await falar(tts_client, {"texto": FRASE})
        assert segunda.status_code == 503
        gate.set()
        assert (await primeira).status_code == 200
    finally:
        gate.set()
        tts_app.state.ml_executor.shutdown()
        tts_app.state.ml_executor = antigo


@requires_db
async def test_log_nao_tem_o_texto(tts_client, caplog):
    caplog.set_level(logging.DEBUG)
    assert (await falar(tts_client, {"texto": f"Meu segredo é {SEGREDO}"})).status_code == 200
    assert SEGREDO not in caplog.text.lower()
    assert any(rec.name == "src.tts" and rec.getMessage().startswith("Voz: ") for rec in caplog.records)


# --- voz real ------------------------------------------------------------------------------------


@pytest.mark.skipif(not REAL_VOICE.is_dir(), reason="voz do Piper não baixada")
def test_voz_real_confere_checksum_e_fala():
    safe_load.verify_checksums(REAL_VOICE, registry.PIPER_MANIFEST)
    voz = registry._create_tts(REAL_VOICE)
    audio, duracao = sintetizar(voz, threading.Lock(), FRASE)
    with wave.open(io.BytesIO(audio)) as wav:
        assert wav.getframerate() == 22_050
        assert wav.getnchannels() == 1
    assert 0.5 < duracao < 5.0
