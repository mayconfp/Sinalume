"""Extração dos sinais no servidor (docs/balanceamento.md): paridade do extrator com o treino, o protocolo
binário (com JPEG malicioso) e o WebSocket /signs/ao-vivo (login, origem, conexão única, capacidade, taxa,
tempo ocioso, mensagens inválidas e nada do quadro no log)."""

import asyncio
import hashlib
import json
import logging
import math
import shutil
import struct
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.core.config import BACKEND_DIR
from src.ml import registry
from src.ml.registry import ModelRegistry
from src.module.signs import ao_vivo, extrator
from src.module.signs.ao_vivo import Capacidade, Fechamento, QuadroInvalido
from src.module.signs.service import TRAVA_TTL_S
from tests.conftest import TEST_ORIGIN, make_client, requires_db

FIXTURE = Path(__file__).parent / "fixtures" / "signs" / "extrator.json"
MEDIAPIPE_DIR = BACKEND_DIR / "models" / "mediapipe"


# --- paridade com o extrator do treino (fixture gerado por `python -m treino.fixtures_extrator`) ---------


@pytest.fixture(scope="module")
def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _arr(valores: list) -> np.ndarray:
    return np.array([np.nan if v is None else v for v in valores], dtype=np.float64)


def _imagem(largura: int, altura: int) -> np.ndarray:
    return ((np.arange(altura * largura * 3, dtype=np.int64) * 7919) % 251).astype(np.uint8).reshape(altura, largura, 3)


def _iguais(a: np.ndarray, b: np.ndarray) -> bool:
    return bool(np.allclose(np.asarray(a, dtype=np.float64).reshape(-1), b, atol=1e-6, equal_nan=True))


def test_montar_quadro_igual_ao_treino(fixture):
    for caso in fixture["montar"]:
        hands = SimpleNamespace(
            handedness=[[SimpleNamespace(score=m["score"], category_name=m["lado"])] for m in caso["maos"]],
            hand_landmarks=[[SimpleNamespace(x=p[0], y=p[1], z=p[2]) for p in m["pontos"]] for m in caso["maos"]],
        )
        corpo = caso["pose"]
        pose = SimpleNamespace(
            pose_landmarks=[] if corpo is None else [[SimpleNamespace(x=p[0], y=p[1], z=p[2]) for p in corpo]]
        )
        assert _iguais(extrator.montar_quadro(hands, pose), _arr(caso["saida"]))


def test_recorte_da_cabeca_igual_ao_treino(fixture):
    for caso in fixture["recortes"]:
        pontos = np.full((49, 3), np.nan, dtype=np.float32)
        pontos[:3, :2] = _arr(caso["pontos"]).reshape(3, 2)
        out = extrator.recorte_cabeca(_imagem(caso["largura"], caso["altura"]), pontos)
        if caso["forma"] is None:
            assert out is None
        else:
            assert out is not None and list(out.shape) == caso["forma"]
            assert hashlib.sha256(out.tobytes()).hexdigest() == caso["sha256"]


def test_blendshapes_e_angulos_iguais_ao_treino(fixture):
    for caso in fixture["rostos"]:
        cats = caso.get("blendshapes")
        face = SimpleNamespace(
            face_blendshapes=[] if cats is None else [[SimpleNamespace(category_name=n, score=s) for n, s in cats]],
            facial_transformation_matrixes=[np.asarray(m, dtype=np.float64) for m in caso.get("matrizes", [])],
        )
        assert _iguais(extrator.blendshapes(face), _arr(caso["rosto"]))
        assert _iguais(extrator.cabeca(face), _arr(caso["cabeca"]))
    for caso in fixture["angulos"]:
        r = np.array([[np.nan if v is None else v for v in linha] for linha in caso["r"]], dtype=np.float64)
        assert _iguais(extrator.angulos(r), _arr(caso["saida"]))


def test_blendshape_fora_de_ordem_para_a_extracao(fixture):
    cats = fixture["rostos"][0]["blendshapes"]
    trocado = [cats[1], cats[0], *cats[2:]]
    face = SimpleNamespace(face_blendshapes=[[SimpleNamespace(category_name=n, score=s) for n, s in trocado]])
    with pytest.raises(ValueError):
        extrator.blendshapes(face)


# --- protocolo --------------------------------------------------------------------------------------


def jpeg(largura: int = 640, altura: int = 480, progressivo: bool = False, qualidade: int = 75) -> bytes:
    y, x = np.mgrid[0:altura, 0:largura]
    img = np.stack([x * 255 // largura, y * 255 // altura, (x + y) * 127 // (largura + altura)], axis=-1).astype(np.uint8)
    params = [cv2.IMWRITE_JPEG_QUALITY, qualidade, cv2.IMWRITE_JPEG_PROGRESSIVE, int(progressivo)]
    ok, buf = cv2.imencode(".jpg", img, params)
    assert ok
    return buf.tobytes()


def quadro(t_ms: float, dados: bytes | None = None, magico: bytes = ao_vivo.MAGICO_QUADRO) -> bytes:
    return ao_vivo.CABECALHO.pack(magico, t_ms) + (jpeg() if dados is None else dados)


def jpeg_falso(largura: int, altura: int, marcador: int = 0xC0) -> bytes:
    """Só o cabeçalho de um JPEG que declara essas dimensões (o resto é lixo)."""
    sof = struct.pack(">BHHB", 8, altura, largura, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8" + bytes([0xFF, marcador]) + struct.pack(">H", 2 + len(sof)) + sof + b"\x00" * 64


@pytest.mark.parametrize("progressivo", [False, True])
def test_dimensoes_do_jpeg_sem_decodificar(progressivo):
    assert ao_vivo.dimensoes_jpeg(jpeg(320, 240, progressivo)) == (320, 240)


def test_decodifica_quadro_valido():
    dados = quadro(12.5)
    t, largura, altura = ao_vivo.ler_cabecalho(dados)
    assert (t, largura, altura) == (12.5, 640, 480)
    rgb = ao_vivo.decodificar(dados, largura, altura)
    assert rgb.shape == (480, 640, 3) and rgb.dtype == np.uint8 and rgb.flags["C_CONTIGUOUS"]


@pytest.mark.parametrize(
    "dados",
    [
        quadro(1.0, b"\x89PNG\r\n\x1a\n" + b"\x00" * 100),  # PNG
        quadro(1.0, b"GIF89a" + b"\x00" * 100),
        quadro(1.0, b"\xff\xd8\xff"),  # truncado
        quadro(1.0, jpeg_falso(60_000, 60_000)),  # bomba de descompressão: nunca decodificada
        quadro(1.0, jpeg_falso(641, 480)),  # lado acima do teto
        quadro(1.0, jpeg_falso(640, 481)),  # pixels acima do teto
        quadro(1.0, jpeg_falso(8, 8)),  # pequeno demais
        quadro(1.0, jpeg_falso(320, 240, marcador=0xC3)),  # sem perdas: recusado
        quadro(1.0, jpeg_falso(320, 240, marcador=0xC9)),  # aritmético: recusado
        quadro(1.0, b"\xff\xd8" + b"\xff\xe0\x00\x04\x00\x00" * 200),  # só segmentos, sem SOF
        quadro(1.0, b"\xff\xd8\xff\xda\x00\x08" + b"\x00" * 64),  # dados antes do SOF
        quadro(1.0, magico=b"XXXX"),
        quadro(math.nan),
        quadro(math.inf),
        quadro(-1.0),
        quadro(2.0**60),
        b"SQF1",  # só o mágico
        quadro(1.0, jpeg() + b"\x00" * ao_vivo.MAX_BYTES_QUADRO),  # grande demais
    ],
)
def test_quadro_malicioso_e_recusado_antes_de_decodificar(dados, monkeypatch):
    def nunca(*_a, **_k):
        raise AssertionError("decodificou um quadro que devia ter sido recusado")

    monkeypatch.setattr(cv2, "imdecode", nunca)
    with pytest.raises(QuadroInvalido):
        ao_vivo.ler_cabecalho(dados)


def test_jpeg_que_nao_decodifica_nas_dimensoes_declaradas_e_recusado():
    dados = quadro(1.0, jpeg_falso(320, 240))
    _, largura, altura = ao_vivo.ler_cabecalho(dados)
    with pytest.raises(QuadroInvalido):
        ao_vivo.decodificar(dados, largura, altura)


def _quadro_falso(ts: int = 0) -> extrator.Quadro:
    pontos = np.full((49, 3), np.nan, dtype=np.float32)
    pontos[0] = (0.25, 0.5, 0.1)
    return extrator.Quadro(
        pontos=pontos,
        rosto=np.linspace(0, 1, 52, dtype=np.float32),
        cabeca=np.array([1.5, -2.0, 3.25], dtype=np.float32),
        tempos=(4.0, 5.0, math.nan),
    )


def test_resposta_tem_so_os_numeros_do_quadro():
    dados = ao_vivo.codificar_resposta(42.5, _quadro_falso())
    assert len(dados) == ao_vivo.TAMANHO_RESPOSTA == 12 + (98 + 52 + 3 + 3) * 4
    magico, t = ao_vivo.CABECALHO.unpack_from(dados)
    assert (magico, t) == (b"SPF1", 42.5)
    v = np.frombuffer(dados, dtype="<f4", offset=12)
    assert v[0] == 0.25 and v[1] == 0.5 and np.isnan(v[2])  # só x e y (o z não sai)
    assert np.allclose(v[98:150], np.linspace(0, 1, 52))
    assert list(v[150:153]) == [1.5, -2.0, 3.25]
    assert list(v[153:155]) == [4.0, 5.0] and np.isnan(v[155])


def test_capacidade():
    c = Capacidade(2)
    assert c.ocupar() and c.ocupar() and not c.ocupar()
    c.liberar()
    assert c.ocupar()


# --- modelos do MediaPipe no registry ---------------------------------------------------------------


@pytest.fixture
def pasta_mediapipe(tmp_path) -> Path:
    if not all((MEDIAPIPE_DIR / n).is_file() for n in extrator.TAREFAS):
        pytest.skip("modelos do MediaPipe não baixados (scripts/fetch_models)")
    destino = tmp_path / "mediapipe"
    shutil.copytree(MEDIAPIPE_DIR, destino)
    return destino


def test_registry_carrega_os_task_conferidos(pasta_mediapipe):
    tarefas = registry.load_mediapipe_tasks(pasta_mediapipe)
    assert set(tarefas) == set(extrator.TAREFAS) and all(len(b) > 1000 for b in tarefas.values())


def test_registry_recusa_task_adulterado_ou_ausente(pasta_mediapipe):
    alvo = pasta_mediapipe / "hand_landmarker.task"
    dados = bytearray(alvo.read_bytes())
    dados[100] ^= 0xFF
    alvo.write_bytes(bytes(dados))
    with pytest.raises(registry.ModelLoadError):
        registry.load_mediapipe_tasks(pasta_mediapipe)
    alvo.unlink()
    with pytest.raises(registry.ModelLoadError):
        registry.load_mediapipe_tasks(pasta_mediapipe)


def test_extrator_real_num_quadro_sem_pessoa(pasta_mediapipe):
    """O MediaPipe de verdade, com os bytes conferidos: sem pessoa, tudo NaN e os tempos medidos."""
    ex = extrator.Extrator(registry.load_mediapipe_tasks(pasta_mediapipe))
    try:
        dados = quadro(0.0)
        _, largura, altura = ao_vivo.ler_cabecalho(dados)
        resultado = ex.quadro(ao_vivo.decodificar(dados, largura, altura), 0)
    finally:
        ex.close()
    assert resultado.pontos.shape == (49, 3) and np.isnan(resultado.pontos).all()
    assert np.isnan(resultado.rosto).all() and np.isnan(resultado.cabeca).all()
    assert resultado.tempos[0] >= 0 and resultado.tempos[1] >= 0 and math.isnan(resultado.tempos[2])


def test_uvicorn_limita_o_tamanho_da_mensagem():
    from scripts import run_api
    from tests.conftest import make_settings

    assert run_api.uvicorn_options(make_settings(), 8000)["ws_max_size"] == ao_vivo.MAX_BYTES_QUADRO


# --- WebSocket /signs/ao-vivo -----------------------------------------------------------------------


class ClienteWs:
    """Cliente ASGI mínimo de WebSocket (o httpx não fala WebSocket), no mesmo event loop do app."""

    def __init__(self, app, cookies: str | None, origin: str | None = TEST_ORIGIN, ip: str = "127.0.0.1"):
        headers = [(b"host", b"testserver")]
        if origin is not None:
            headers.append((b"origin", origin.encode()))
        if cookies:
            headers.append((b"cookie", cookies.encode()))
        self.scope = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "scheme": "wss",
            "server": ("testserver", 443),
            "client": (ip, 50000),
            "root_path": "",
            "path": "/signs/ao-vivo",
            "raw_path": b"/signs/ao-vivo",
            "query_string": b"",
            "headers": headers,
            "subprotocols": [],
        }
        self.app = app
        self.entrada: asyncio.Queue = asyncio.Queue()
        self.saida: asyncio.Queue = asyncio.Queue()
        self.tarefa: asyncio.Task | None = None

    async def abrir(self) -> dict:
        await self.entrada.put({"type": "websocket.connect"})
        self.tarefa = asyncio.create_task(self.app(self.scope, self.entrada.get, self.saida.put))
        return await self.proxima()

    async def proxima(self, timeout: float = 10) -> dict:
        return await asyncio.wait_for(self.saida.get(), timeout)

    async def enviar(self, dados: bytes | str) -> None:
        chave = "bytes" if isinstance(dados, bytes) else "text"
        await self.entrada.put({"type": "websocket.receive", chave: dados})

    async def sair(self) -> None:
        await self.entrada.put({"type": "websocket.disconnect", "code": 1000})
        if self.tarefa is not None:
            await asyncio.wait_for(self.tarefa, 15)

    async def fim(self) -> None:
        if self.tarefa is not None:
            await asyncio.wait_for(self.tarefa, 15)


def cookies_de(http) -> str:
    return "; ".join(f"{c.name}={c.value}" for c in http.cookies.jar)


class FalsoExtrator:
    """No lugar do MediaPipe: registra o que recebeu e devolve um quadro fixo."""

    criados: list["FalsoExtrator"] = []

    def __init__(self, modelos):
        assert set(modelos) == set(extrator.TAREFAS)
        self.recebidos: list[tuple[tuple[int, ...], int]] = []
        self.fechado = False
        FalsoExtrator.criados.append(self)

    def quadro(self, rgb: np.ndarray, ts: int) -> extrator.Quadro:
        self.recebidos.append((rgb.shape, ts))
        return _quadro_falso(ts)

    def close(self) -> None:
        self.fechado = True


@pytest.fixture
def auth_settings_overrides():
    return {"SIGNS_LIVE_RATE_LIMIT": "1000/minute"}


@pytest.fixture
async def live_app(auth_app):
    FalsoExtrator.criados = []
    auth_app.state.models = ModelRegistry(
        whisper=None, translator=None, neural_enabled=False, bundle_index={},
        mediapipe={n: b"x" for n in extrator.TAREFAS},
    )
    auth_app.state.signs_live_factory = FalsoExtrator
    auth_app.state.signs_live = Capacidade(2)
    return auth_app


@pytest.fixture
async def logado(live_app):
    from tests.auth_support import active_user

    async with make_client(live_app) as http:
        await active_user(http, live_app)
        yield http


def mudar(app, **valores) -> None:
    app.state.settings = app.state.settings.model_copy(update=valores)


@requires_db
async def test_extrai_quadros_em_ordem_e_devolve_so_numeros(live_app, logado):
    ws = ClienteWs(live_app, cookies_de(logado))
    assert (await ws.abrir())["type"] == "websocket.accept"
    for t in (10.0, 10.4, 43.9):
        await ws.enviar(quadro(t))
        resposta = await ws.proxima()
        assert resposta["type"] == "websocket.send"
        dados = resposta["bytes"]
        assert len(dados) == ao_vivo.TAMANHO_RESPOSTA and ao_vivo.CABECALHO.unpack_from(dados) == (b"SPF1", t)
    await ws.sair()
    (ex,) = FalsoExtrator.criados
    assert [shape for shape, _ in ex.recebidos] == [(480, 640, 3)] * 3
    assert [ts for _, ts in ex.recebidos] == [10, 11, 43]  # ms inteiro estritamente crescente
    assert ex.fechado
    assert live_app.state.signs_live.em_uso == 0
    # A conexão única foi liberada: abre de novo
    outra = ClienteWs(live_app, cookies_de(logado))
    assert (await outra.abrir())["type"] == "websocket.accept"
    await outra.sair()


@requires_db
async def test_sem_login_fecha_para_renovar_a_sessao(live_app):
    ws = ClienteWs(live_app, cookies=None)
    assert (await ws.abrir())["type"] == "websocket.accept"
    assert (await ws.proxima()) == {"type": "websocket.close", "code": Fechamento.SEM_SESSAO, "reason": ""}
    await ws.fim()
    assert FalsoExtrator.criados == []


@requires_db
async def test_sessao_encerrada_no_logout_e_recusada(live_app, logado):
    from tests.auth_support import csrf

    cookies = cookies_de(logado)
    assert (await logado.post("/auth/logout", headers=csrf(logado))).status_code == 200
    ws = ClienteWs(live_app, cookies)
    await ws.abrir()
    assert (await ws.proxima())["code"] == Fechamento.SEM_SESSAO
    await ws.fim()


@requires_db
@pytest.mark.parametrize("origin", [None, "https://evil.example", "null", TEST_ORIGIN + ".evil.example"])
async def test_origem_fora_da_lista_e_recusada_no_handshake(live_app, logado, origin):
    ws = ClienteWs(live_app, cookies_de(logado), origin=origin)
    assert (await ws.abrir())["type"] == "websocket.close"  # antes do accept: o handshake falha
    await ws.fim()
    assert FalsoExtrator.criados == []


@requires_db
async def test_uma_conexao_por_usuario(live_app, logado, monkeypatch):
    travas = []
    original = live_app.state.kv.incr

    async def guardar(key, *args, **kwargs):
        if key.startswith("signs-live:conexao:") and key not in travas:
            travas.append(key)
        return await original(key, *args, **kwargs)

    monkeypatch.setattr(live_app.state.kv, "incr", guardar)
    primeira = ClienteWs(live_app, cookies_de(logado))
    assert (await primeira.abrir())["type"] == "websocket.accept"
    segunda = ClienteWs(live_app, cookies_de(logado))
    await segunda.abrir()
    assert (await segunda.proxima())["code"] == Fechamento.JA_CONECTADO
    await segunda.fim()
    await primeira.enviar(quadro(1.0))  # a primeira segue funcionando
    assert (await primeira.proxima())["type"] == "websocket.send"
    # A trava é curta: se o processo cair sem apagá-la, a pessoa espera no máximo TRAVA_TTL_S
    assert len(travas) == 1
    assert 0 < await live_app.state.kv.ttl(travas[0]) <= TRAVA_TTL_S
    await primeira.sair()


@requires_db
async def test_conexao_viva_renova_a_trava(live_app, logado, monkeypatch):
    from src.module.signs import service as servico

    monkeypatch.setattr(servico, "RENOVAR_TRAVA_S", 0)  # renova a cada quadro
    renovacoes = []
    original = live_app.state.kv.set

    async def contar(key, value, ttl_seconds):
        if key.startswith("signs-live:conexao:"):
            renovacoes.append(ttl_seconds)
        await original(key, value, ttl_seconds)

    monkeypatch.setattr(live_app.state.kv, "set", contar)
    ws = ClienteWs(live_app, cookies_de(logado))
    assert (await ws.abrir())["type"] == "websocket.accept"
    for t in (1.0, 2.0):
        await ws.enviar(quadro(t))
        assert (await ws.proxima())["type"] == "websocket.send"
    await ws.sair()
    assert renovacoes and all(ttl == TRAVA_TTL_S for ttl in renovacoes)


@requires_db
async def test_servidor_cheio_recusa_e_a_pagina_fica_no_aparelho(live_app, logado):
    from tests.auth_support import active_user

    live_app.state.signs_live = Capacidade(1)
    primeira = ClienteWs(live_app, cookies_de(logado))
    assert (await primeira.abrir())["type"] == "websocket.accept"
    async with make_client(live_app) as outra_pessoa:
        await active_user(outra_pessoa, live_app)
        ws = ClienteWs(live_app, cookies_de(outra_pessoa))
        await ws.abrir()
        assert (await ws.proxima())["code"] == Fechamento.INDISPONIVEL
        await ws.fim()
    await primeira.sair()
    assert len(FalsoExtrator.criados) == 1


@requires_db
@pytest.mark.parametrize("desligar", ["config", "sem_modelos", "sem_mediapipe"])
async def test_desligado_ou_sem_modelos_responde_indisponivel(live_app, logado, desligar):
    if desligar == "config":
        mudar(live_app, SIGNS_LIVE_ENABLED=False)
    elif desligar == "sem_modelos":
        live_app.state.models = None
    else:
        live_app.state.models = ModelRegistry(whisper=None, translator=None, neural_enabled=False)
    ws = ClienteWs(live_app, cookies_de(logado))
    await ws.abrir()
    assert (await ws.proxima())["code"] == Fechamento.INDISPONIVEL
    await ws.fim()


@requires_db
async def test_rate_limit_para_abrir(live_app, logado):
    mudar(live_app, SIGNS_LIVE_RATE_LIMIT="1/minute")
    ws = ClienteWs(live_app, cookies_de(logado))
    assert (await ws.abrir())["type"] == "websocket.accept"
    await ws.sair()
    de_novo = ClienteWs(live_app, cookies_de(logado))
    await de_novo.abrir()
    assert (await de_novo.proxima())["code"] == Fechamento.LIMITE
    await de_novo.fim()


@requires_db
@pytest.mark.parametrize(
    ("mensagem", "codigo"),
    [
        ("texto no lugar do quadro", Fechamento.INVALIDO),
        (quadro(1.0, b"\x89PNG\r\n\x1a\n" + b"\x00" * 100), Fechamento.INVALIDO),
        (quadro(1.0, jpeg_falso(60_000, 60_000)), Fechamento.INVALIDO),
        (quadro(1.0, jpeg_falso(320, 240)), Fechamento.INVALIDO),  # cabeçalho certo, imagem não decodifica
        (quadro(math.nan), Fechamento.INVALIDO),
        (b"\x00" * (ao_vivo.MAX_BYTES_QUADRO + 1), Fechamento.GRANDE),
    ],
)
async def test_mensagem_invalida_fecha_a_conexao(live_app, logado, mensagem, codigo):
    ws = ClienteWs(live_app, cookies_de(logado))
    await ws.abrir()
    await ws.enviar(mensagem)
    assert (await ws.proxima())["code"] == codigo
    await ws.fim()
    (ex,) = FalsoExtrator.criados
    assert ex.recebidos == [] and ex.fechado
    assert live_app.state.signs_live.em_uso == 0


@requires_db
@pytest.mark.parametrize("segundo", [5.0, 4.0])
async def test_tempo_que_nao_cresce_fecha_a_conexao(live_app, logado, segundo):
    ws = ClienteWs(live_app, cookies_de(logado))
    await ws.abrir()
    await ws.enviar(quadro(5.0))
    assert (await ws.proxima())["type"] == "websocket.send"
    await ws.enviar(quadro(segundo))
    assert (await ws.proxima())["code"] == Fechamento.INVALIDO
    await ws.fim()


@requires_db
async def test_quadros_acima_da_taxa_fecham_a_conexao(live_app, logado):
    mudar(live_app, SIGNS_LIVE_MAX_FPS=1)
    ws = ClienteWs(live_app, cookies_de(logado))
    await ws.abrir()
    for i in range(1 + 5 + 1):  # o teto, a folga e mais um, dentro de um segundo
        await ws.enviar(quadro(float(i)))
    respostas = [await ws.proxima() for _ in range(7)]
    assert [r["type"] for r in respostas[:6]] == ["websocket.send"] * 6
    assert respostas[6]["code"] == Fechamento.LIMITE
    await ws.fim()


@requires_db
async def test_conexao_ociosa_e_fechada(live_app, logado):
    mudar(live_app, SIGNS_LIVE_IDLE_SECONDS=0.2)
    ws = ClienteWs(live_app, cookies_de(logado))
    await ws.abrir()
    assert (await ws.proxima())["code"] == Fechamento.OCIOSO
    await ws.fim()
    assert FalsoExtrator.criados[0].fechado


@requires_db
async def test_sessao_tem_duracao_maxima(live_app, logado):
    mudar(live_app, SIGNS_LIVE_MAX_SECONDS=0.3, SIGNS_LIVE_IDLE_SECONDS=5.0)
    ws = ClienteWs(live_app, cookies_de(logado))
    await ws.abrir()
    await ws.enviar(quadro(1.0))
    assert (await ws.proxima())["type"] == "websocket.send"
    assert (await ws.proxima())["code"] == Fechamento.EXPIROU
    await ws.fim()


@requires_db
async def test_erro_do_extrator_fecha_sem_detalhe(live_app, logado, caplog):
    class Quebrado(FalsoExtrator):
        def quadro(self, rgb, ts):
            raise RuntimeError("detalhe interno que não pode vazar")

    live_app.state.signs_live_factory = Quebrado
    ws = ClienteWs(live_app, cookies_de(logado))
    await ws.abrir()
    with caplog.at_level(logging.INFO):
        await ws.enviar(quadro(1.0))
        assert (await ws.proxima()) == {"type": "websocket.close", "code": Fechamento.INTERNO, "reason": ""}
        await ws.fim()
    assert "detalhe interno" not in caplog.text
    assert FalsoExtrator.criados[0].fechado


@requires_db
async def test_nada_do_quadro_vai_para_o_log(live_app, logado, caplog):
    ws = ClienteWs(live_app, cookies_de(logado))
    with caplog.at_level(logging.DEBUG):
        await ws.abrir()
        for t in (1.0, 2.0):
            await ws.enviar(quadro(t))
            await ws.proxima()
        await ws.sair()
    mensagens = [r.getMessage() for r in caplog.records if r.name == "src.signs"]
    assert mensagens and all(m.startswith("Extração ao vivo") for m in mensagens)
    texto = "\n".join(mensagens)
    assert "SQF1" not in texto and "\\xff\\xd8" not in texto
    for r in caplog.records:
        assert not any(isinstance(a, (bytes, bytearray, np.ndarray)) for a in (r.args or ()))
