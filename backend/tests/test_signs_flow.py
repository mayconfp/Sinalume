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
