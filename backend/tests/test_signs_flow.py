"""signs/: classificador em numpy (paridade com o torch do treino) e carregamento seguro (docs/machine-learning.md)."""

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from src.ml import registry, safe_load
from src.module.signs import gru

FIXTURE = Path(__file__).parent / "fixtures" / "signs"


@pytest.fixture(scope="module")
def esperado() -> dict:
    return json.loads((FIXTURE / "esperado.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def modelo() -> gru.Classificador:
    safe_load.verify_checksums(FIXTURE, FIXTURE / "signs.sha256")
    return gru.carregar(FIXTURE)


# --- paridade com o torch ------------------------------------------------------------------------------


def test_gru_em_numpy_bate_com_o_torch(modelo, esperado):
    x = np.array(esperado["x"], dtype=np.float32)
    assert np.allclose(modelo.maos.proba(x[:, :, :101]), esperado["maos"], atol=1e-5)
    assert np.allclose(modelo.rosto.proba(x), esperado["rosto"], atol=1e-5)
    assert np.allclose(modelo.proba(x), esperado["fusao"], atol=1e-5)


def test_fusao_com_peso_zero_e_so_o_modelo_sem_rosto(esperado):
    p = np.array(esperado["maos"])
    assert np.allclose(gru.fundir(p, np.array(esperado["rosto"]), 0.0), p, atol=1e-7)


def test_previsao_traz_os_3_mais_provaveis_sem_o_nenhum(modelo, esperado):
    x = np.array(esperado["x"], dtype=np.float32)
    for i in range(len(x)):
        prev = modelo.prever(x[i])
        p = np.array(esperado["fusao"][i])
        nomes = [n for n, _ in prev.top]
        assert len(nomes) == 3 and "_NENHUM" not in nomes
        assert [round(v, 6) for _, v in prev.top] == sorted((round(v, 6) for _, v in prev.top), reverse=True)
        melhor = modelo.classes[int(p.argmax())]
        if melhor == "_NENHUM" or p.max() < modelo.limite:
            assert prev.sinal is None
        else:
            assert prev.sinal == melhor


def test_limite_de_confianca_vira_nenhum_sinal(modelo, esperado):
    alto = gru.Classificador(**{**modelo.__dict__, "limite": 0.999})
    assert alto.prever(np.array(esperado["x"][0], dtype=np.float32)).sinal is None


@pytest.mark.parametrize("forma", [(32, 101), (31, 178), (32, 179), (1, 32, 178)])
def test_entrada_com_formato_errado_e_recusada(modelo, forma):
    with pytest.raises(ValueError):
        modelo.prever(np.zeros(forma, dtype=np.float32))


# --- carregamento seguro -------------------------------------------------------------------------------


@pytest.fixture
def copia(tmp_path) -> Path:
    destino = tmp_path / "signs"
    shutil.copytree(FIXTURE, destino)
    return destino


def _regravar(path: Path, **mudancas) -> None:
    with np.load(path, allow_pickle=False) as z:
        arrays = {k: z[k] for k in z.files}
    for k, v in mudancas.items():
        if v is None:
            arrays.pop(k)
        else:
            arrays[k] = v
    np.savez(path, **arrays)


@pytest.mark.parametrize(
    "mudanca",
    [
        {"media": np.full(101, np.nan, np.float32)},  # NaN
        {"desvio": np.zeros(101, np.float32)},  # desvio zero
        {"saida.1.bias": np.zeros(5, np.float32)},  # formato errado
        {"media": np.zeros(101, np.float64)},  # outro dtype
        {"gru.bias_hh_l1": None},  # faltando
        {"extra": np.zeros(1, np.float32)},  # array a mais
    ],
)
def test_pesos_adulterados_sao_recusados(copia, mudanca):
    _regravar(copia / "maos.npz", **mudanca)
    with pytest.raises(gru.ModeloInvalido):
        gru.carregar(copia)


def test_npz_com_pickle_nao_e_lido(copia):
    _regravar(copia / "maos.npz", media=np.array([{"x": 1}], dtype=object))
    with pytest.raises(ValueError):  # allow_pickle=False: o numpy recusa antes de executar qualquer coisa
        gru.carregar(copia)


@pytest.mark.parametrize(
    "mudanca",
    [
        {"formato": "outro"},
        {"versao": 2},
        {"nenhum": "NAO_EXISTE"},
        {"peso_rosto": 1.5},
        {"limite": 1.0},
        {"classes": ["A", "A", "B", "_NENHUM"]},
        {"classes": ["A", "_NENHUM"]},  # menos classes que os pesos
    ],
)
def test_signs_json_invalido_e_recusado(copia, mudanca):
    meta = json.loads((copia / "signs.json").read_text(encoding="utf-8"))
    (copia / "signs.json").write_text(json.dumps({**meta, **mudanca}), encoding="utf-8")
    with pytest.raises(gru.ModeloInvalido):
        gru.carregar(copia)


def test_checksum_do_fixture_confere_e_detecta_adulteracao(copia):
    safe_load.verify_checksums(copia, copia / "signs.sha256")
    (copia / "signs.json").write_text("{}", encoding="utf-8")
    with pytest.raises(safe_load.ChecksumError):
        safe_load.verify_checksums(copia, copia / "signs.sha256")


def test_registry_recusa_signs_json_invalido_mesmo_com_checksum(copia, monkeypatch):
    (copia / "signs.json").write_text("{}", encoding="utf-8")
    with pytest.raises(registry.ModelLoadError, match="Sinais"):
        registry._create_signs(copia)


def test_manifesto_do_modelo_real_esta_versionado():
    nomes = safe_load.read_manifest(registry.SIGNS_MANIFEST)
    assert set(nomes) == {"maos.npz", "rosto.npz", "signs.json"}


# --- rota POST /signs/classificar ----------------------------------------------------------------------

from src.ml.registry import ModelRegistry  # noqa: E402
from src.module.signs import service as signs_service  # noqa: E402
from tests.conftest import make_client, requires_db  # noqa: E402


def corpo(x: np.ndarray, magico: bytes = signs_service.MAGICO, versao: tuple[int, int] = (3, 2)) -> bytes:
    n_quadros, n_atributos = x.shape
    cab = signs_service.CABECALHO.pack(magico, versao[0], versao[1], n_quadros, n_atributos)
    return cab + x.astype("<f4").tobytes()


@pytest.fixture
def auth_settings_overrides():
    return {"SIGNS_RATE_LIMIT": "1000/minute", "SIGNS_HOURLY_LIMIT": "10000/hour"}


@pytest.fixture
async def signs_app(auth_app, modelo):
    auth_app.state.models = ModelRegistry(
        whisper=None, translator=None, neural_enabled=False, bundle_index={}, signs=modelo
    )
    return auth_app


@pytest.fixture
async def signs_client(signs_app):
    from tests.auth_support import active_user

    async with make_client(signs_app) as http:
        await active_user(http, signs_app)
        yield http


async def post_sinal(client, data: bytes, content_type: str = "application/octet-stream", com_csrf: bool = True):
    from tests.auth_support import csrf

    headers = {**(csrf(client) if com_csrf else {}), "Content-Type": content_type}
    return await client.post("/signs/classificar", content=data, headers=headers)


@requires_db
async def test_classifica_um_sinal(signs_client, modelo, esperado):
    x = np.array(esperado["x"][0], dtype=np.float32)
    r = await post_sinal(signs_client, corpo(x))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"sinal", "candidatos"}
    prev = modelo.prever(x)
    assert body["sinal"] == prev.sinal
    assert [c["sinal"] for c in body["candidatos"]] == [s for s, _ in prev.top]
    assert all(set(c) == {"sinal", "probabilidade"} for c in body["candidatos"])


@requires_db
async def test_sem_csrf_e_recusado(signs_client, esperado):
    r = await post_sinal(signs_client, corpo(np.array(esperado["x"][0], dtype=np.float32)), com_csrf=False)
    assert r.status_code == 403


@requires_db
async def test_sem_login_e_recusado(signs_app, esperado):
    async with make_client(signs_app) as http:
        r = await http.post(
            "/signs/classificar", content=corpo(np.array(esperado["x"][0], dtype=np.float32)),
            headers={"Content-Type": "application/octet-stream"},
        )
    assert r.status_code in (401, 403)


def _x(esperado) -> np.ndarray:
    return np.array(esperado["x"][0], dtype=np.float32)


@requires_db
@pytest.mark.parametrize(
    ("montar", "status"),
    [
        (lambda x: corpo(x)[:-4], 400),  # 1 valor a menos
        (lambda x: corpo(x) + b"\0\0\0\0", 413),  # 1 valor a mais
        (lambda x: b"\0" * (32 * 1024 + 1), 413),  # acima do limite do middleware
        (lambda x: b"", 400),  # vazio
        (lambda x: corpo(x, magico=b"PNG\x89"), 400),  # outro formato
        (lambda x: corpo(x, versao=(2, 2)), 400),  # normalização de outra versão
        (lambda x: corpo(x, versao=(3, 1)), 400),  # rosto de outra versão
        (lambda x: corpo(np.where(np.arange(x.size).reshape(x.shape) == 7, np.nan, x)), 400),  # NaN
        (lambda x: corpo(np.where(np.arange(x.size).reshape(x.shape) == 7, np.inf, x)), 400),  # infinito
        (lambda x: corpo(np.full_like(x, 51.0)), 400),  # fora do limite
    ],
)
async def test_corpo_malicioso_ou_errado_e_recusado(signs_client, esperado, montar, status):
    r = await post_sinal(signs_client, montar(_x(esperado)))
    assert r.status_code == status, r.text


@requires_db
@pytest.mark.parametrize("content_type", ["application/json", "image/png", "text/plain", "multipart/form-data"])
async def test_so_aceita_octet_stream(signs_client, esperado, content_type):
    r = await post_sinal(signs_client, corpo(_x(esperado)), content_type=content_type)
    assert r.status_code == 415


@requires_db
async def test_json_no_lugar_do_tensor_e_recusado(signs_client):
    r = await post_sinal(signs_client, b'{"sinal": "AZUL", "extra": 1}', content_type="application/json")
    assert r.status_code == 415


@requires_db
async def test_sem_classificador_carregado_responde_503(signs_app, esperado):
    from tests.auth_support import active_user

    signs_app.state.models = ModelRegistry(whisper=None, translator=None, neural_enabled=False, bundle_index={})
    async with make_client(signs_app) as http:
        await active_user(http, signs_app)
        r = await post_sinal(http, corpo(_x(esperado)))
    assert r.status_code == 503


@requires_db
async def test_nada_do_tensor_aparece_no_log(signs_client, esperado, caplog):
    x = _x(esperado)
    with caplog.at_level("DEBUG"):
        r = await post_sinal(signs_client, corpo(x))
    assert r.status_code == 200
    texto = " ".join(rec.getMessage() for rec in caplog.records)
    for v in x.ravel()[:50]:
        if v != 0:
            assert f"{v:.2f}" not in texto
    assert [rec.getMessage() for rec in caplog.records if rec.name == "src.signs"] != []
    assert all(rec.getMessage().startswith("Sinal classificado: ") for rec in caplog.records if rec.name == "src.signs")


@requires_db
@pytest.mark.parametrize("overrides", [{"SIGNS_RATE_LIMIT": "2/minute"}])
async def test_rate_limit_por_usuario(auth_app, modelo, esperado, overrides):
    from tests.auth_support import active_user

    auth_app.state.settings = auth_app.state.settings.model_copy(update=overrides)
    auth_app.state.models = ModelRegistry(
        whisper=None, translator=None, neural_enabled=False, bundle_index={}, signs=modelo
    )
    async with make_client(auth_app) as http:
        await active_user(http, auth_app)
        codigos = [(await post_sinal(http, corpo(_x(esperado)))).status_code for _ in range(3)]
    assert codigos == [200, 200, 429]


# --- pesos para classificar no aparelho ---------------------------------------------------------------

import dataclasses  # noqa: E402

from scripts import exportar_pesos_web  # noqa: E402
from src.module.signs import pesos_web  # noqa: E402

CC_BY = gru.Licenca("minds", "MINDS-Libras", "CC-BY-4.0", "https://doi.org/10.5281/zenodo.2667329")


def _com_licencas(modelo: gru.Classificador, *licencas: gru.Licenca) -> gru.Classificador:
    return dataclasses.replace(modelo, licencas=licencas)


def _ler_sgw1(dados: bytes) -> tuple[tuple, dict, np.ndarray]:
    cab = pesos_web.CABECALHO.unpack_from(dados)
    inicio = pesos_web.CABECALHO.size
    meta = json.loads(dados[inicio : inicio + cab[-1]].decode("utf-8"))
    pesos_inicio = inicio + cab[-1] + (-(inicio + cab[-1]) % 4)
    return cab, meta, np.frombuffer(dados, dtype="<f4", offset=pesos_inicio)


def test_fixture_do_navegador_e_o_que_o_gerador_produz():
    texto = exportar_pesos_web.gerar()
    assert (exportar_pesos_web.DESTINO / exportar_pesos_web.JSON).read_text(encoding="utf-8") == texto


def test_arquivo_sgw1_tem_os_pesos_exatos_na_ordem_fixa(modelo):
    dados = pesos_web.montar(_com_licencas(modelo, CC_BY))
    assert dados == pesos_web.montar(_com_licencas(modelo, CC_BY))  # determinístico
    cab, meta, pesos = _ler_sgw1(dados)
    assert cab[:5] == (b"SGW1", 1, modelo.versao_normalizacao, modelo.versao_rosto, modelo.n_quadros)
    assert meta["classes"] == list(modelo.classes) and meta["nenhum"] == modelo.nenhum
    assert meta["maos"] == {"oculto": 6, "camadas": 2, "n_atributos": 101}
    assert "MINDS-Libras (CC-BY-4.0" in meta["atribuicao"]
    esperados = np.concatenate([a.astype("<f4").ravel() for g in (modelo.maos, modelo.rosto) for a in pesos_web._arrays(g)])
    np.testing.assert_array_equal(pesos, esperados)


@pytest.mark.parametrize(
    ("licencas", "pode"),
    [
        ((), False),  # sem licença registrada (o fixture)
        ((CC_BY,), True),
        ((CC_BY, gru.Licenca("cc0", "X", "CC0-1.0", "r")), True),
        ((CC_BY, gru.Licenca("popsign", "PopSign", "CC-BY-NC-4.0", "r")), False),
        ((gru.Licenca("proprio", "Sinalume", "dado-de-usuario", "r"),), False),
    ],
)
def test_so_licencas_redistribuiveis_vao_ao_navegador(modelo, licencas, pode):
    assert pesos_web.pode_ir_ao_navegador(_com_licencas(modelo, *licencas)) is pode


def test_signs_json_com_licencas_malformadas_e_recusado(copia):
    meta = json.loads((copia / "signs.json").read_text(encoding="utf-8"))
    meta["licencas"] = [{"fonte": "x", "nome": 1, "licenca": "CC-BY-4.0", "registro": "r"}]
    (copia / "signs.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(gru.ModeloInvalido, match="licenças"):
        gru.carregar(copia)


@pytest.fixture
async def pesos_client(auth_app, modelo):
    from tests.auth_support import active_user

    auth_app.state.models = ModelRegistry(
        whisper=None, translator=None, neural_enabled=False, bundle_index={}, signs=_com_licencas(modelo, CC_BY)
    )
    async with make_client(auth_app) as http:
        await active_user(http, auth_app)
        yield http


@requires_db
async def test_pesos_entregues_com_login_sem_cache(pesos_client, modelo, caplog):
    caplog.set_level("INFO", logger="src.signs")
    response = await pesos_client.get("/signs/pesos")
    assert response.status_code == 200
    assert response.content == pesos_web.montar(_com_licencas(modelo, CC_BY))
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert all("SGW1" not in rec.getMessage() for rec in caplog.records)


@requires_db
async def test_pesos_sem_login_da_401(auth_app, modelo):
    auth_app.state.models = ModelRegistry(
        whisper=None, translator=None, neural_enabled=False, bundle_index={}, signs=_com_licencas(modelo, CC_BY)
    )
    async with make_client(auth_app) as http:
        assert (await http.get("/signs/pesos")).status_code == 401


@requires_db
async def test_pesos_de_modelo_sem_licenca_liberada_da_404(signs_client):
    response = await signs_client.get("/signs/pesos")  # o fixture não tem licença registrada
    assert response.status_code == 404
    assert b"SGW1" not in response.content


@requires_db
@pytest.mark.parametrize("auth_settings_overrides", [{"SIGNS_BROWSER_ENABLED": False}])
async def test_pesos_com_o_recurso_desligado_da_404(pesos_client):
    assert (await pesos_client.get("/signs/pesos")).status_code == 404


@requires_db
@pytest.mark.parametrize("auth_settings_overrides", [{"SIGNS_WEIGHTS_RATE_LIMIT": "2/hour"}])
async def test_pesos_tem_limite_proprio(pesos_client):
    codigos = [(await pesos_client.get("/signs/pesos")).status_code for _ in range(3)]
    assert codigos == [200, 200, 429]


@requires_db
async def test_pesos_nao_aceitam_post_nem_parametro_de_caminho(pesos_client):
    from tests.auth_support import csrf

    assert (await pesos_client.post("/signs/pesos", headers=csrf(pesos_client))).status_code == 405
    assert (await pesos_client.get("/signs/pesos/../../.env")).status_code == 404


# --- Vocabulário (guia "Sinais que eu reconheço") ------------------------------------------------------

import unicodedata  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from src.module.signs.vocabulario import AVATAR_ESPECIAIS, no_avatar  # noqa: E402

_MACA_NFD = unicodedata.normalize("NFD", "MAÇÃ")
_BUNDLES = {"AMOR": "AMOR", "BOM": "BOM", "DIA": "DIA", "I": "I", "A": "A", "MAÇÃ": _MACA_NFD}


@pytest.fixture
async def vocab_app(auth_app):
    modelo = SimpleNamespace(classes=("AMOR", "BOM-DIA", "IA", "MAÇÃ", "SEM_AVATAR", "_NENHUM"), nenhum="_NENHUM")
    auth_app.state.models = ModelRegistry(
        whisper=None, translator=None, neural_enabled=False, bundle_index=dict(_BUNDLES), signs=modelo
    )
    return auth_app


@requires_db
async def test_vocabulario_lista_os_sinais_e_a_forma_no_avatar(vocab_app):
    from tests.auth_support import active_user

    async with make_client(vocab_app) as http:
        await active_user(http, vocab_app)
        r = await http.get("/signs/vocabulario")
    assert r.status_code == 200, r.text
    assert r.headers["Cache-Control"] == "no-store"
    assert r.json() == {
        "sinais": [
            {"nome": "AMOR", "avatar": ["AMOR"]},
            {"nome": "BOM-DIA", "avatar": ["BOM", "DIA"]},
            {"nome": "IA", "avatar": ["I", "A"]},
            {"nome": "MAÇÃ", "avatar": [_MACA_NFD]},
            {"nome": "SEM_AVATAR", "avatar": None},
        ]
    }


@requires_db
async def test_vocabulario_exige_login_e_modelo(vocab_app):
    from tests.auth_support import active_user

    async with make_client(vocab_app) as http:
        assert (await http.get("/signs/vocabulario")).status_code == 401
        await active_user(http, vocab_app)
        vocab_app.state.models = ModelRegistry(whisper=None, translator=None, neural_enabled=False)
        assert (await http.get("/signs/vocabulario")).status_code == 503


@requires_db
async def test_vocabulario_tem_rate_limit(vocab_app):
    from src.core.rate_limit import RateLimiter
    from tests.auth_support import active_user

    vocab_app.state.rate_limiter = RateLimiter("async+memory://", "1000/minute")
    vocab_app.state.settings = vocab_app.state.settings.model_copy(update={"SIGNS_VOCAB_RATE_LIMIT": "2/minute"})
    async with make_client(vocab_app) as http:
        await active_user(http, vocab_app)
        codigos = [(await http.get("/signs/vocabulario")).status_code for _ in range(3)]
    assert codigos == [200, 200, 429]


def test_mapa_do_avatar_usa_so_nomes_do_manifesto():
    assert no_avatar("BOM-DIA", {"BOM": "BOM"}) is None  # falta DIA: sem forma no avatar
    assert no_avatar("CASA", {}) is None
    # Os dois sinais com mapa fixo existem no manifesto versionado de verdade.
    indice = registry.load_bundle_index()
    for nome, tokens in AVATAR_ESPECIAIS.items():
        assert no_avatar(nome, indice) == tokens
