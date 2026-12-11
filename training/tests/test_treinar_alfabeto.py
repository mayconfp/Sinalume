"""Treino do alfabeto: carga conferida pelo manifesto, pesos por fonte, treino e salvamento."""

import json

import numpy as np
import pytest

from treino import treinar_alfabeto as T
from treino.alfabeto import saida_dir
from treino.manifesto import sha256


def mao_da_letra(classe: int, rng: np.random.Generator) -> np.ndarray:
    """Mão sintética: cada classe dobra um dedo diferente (pontos distintos), com ruído."""
    p = np.zeros((21, 3), np.float32)
    p[1:, 1] = -np.linspace(0.05, 0.3, 20)
    p[1:, 0] = np.tile(np.linspace(-0.1, 0.1, 5), 4)
    p[1 + classe % 20, 0] += 0.15
    if classe >= 20:  # as seis últimas dobram também outro ponto, para frente (y)
        p[1 + (classe * 7) % 20, 1] += 0.2
    p += rng.normal(0, 0.005, p.shape).astype(np.float32)
    return p + np.array([0.5, 0.7, 0.0], np.float32)


def escrever_fonte(base, chave, n_por_letra, letras=T.CLASSES, seed=0, proporcao=1.0):
    rng = np.random.default_rng(seed)
    pasta = saida_dir(base)
    pasta.mkdir(parents=True, exist_ok=True)
    pontos, letra = [], []
    for c, nome in enumerate(T.CLASSES):
        if nome in letras:
            pontos += [mao_da_letra(c, rng) for _ in range(n_por_letra)]
            letra += [nome] * n_por_letra
    arquivo = pasta / f"{chave}.npz"
    np.savez_compressed(
        arquivo,
        pontos=np.stack(pontos),
        letra=np.array(letra, dtype="<U1"),
        proporcao=np.full(len(letra), proporcao, np.float32),
    )
    manifesto_path = pasta / "manifesto.json"
    manifesto = json.loads(manifesto_path.read_text(encoding="utf-8")) if manifesto_path.exists() else {"fontes": {}}
    manifesto["fontes"][chave] = {"arquivos": {arquivo.name: sha256(arquivo)}}
    manifesto_path.write_text(json.dumps(manifesto), encoding="utf-8")


def test_pesos_iguais_por_letra_e_por_fonte_dentro_da_letra():
    d = T.Dados(
        x=np.zeros((7, 63), np.float32),
        y=np.array([0, 0, 0, 0, 1, 0, 1]),
        fonte=np.array(["a", "a", "a", "a", "a", "b", "b"]),
    )
    w = T.pesos_amostras(d)
    assert np.isclose(w.sum(), 1)
    assert np.isclose(w[d.y == 0].sum(), 0.5) and np.isclose(w[d.y == 1].sum(), 0.5)
    assert np.isclose(w[:4].sum(), w[5])  # na letra 0, a fonte com 4 amostras pesa o mesmo que a com 1


def test_fonte_com_poucas_letras_nao_infla_essas_letras():
    y = np.array([*range(26), *range(26), 0, 1])
    fonte = np.array(["a"] * 26 + ["b"] * 26 + ["pequena"] * 2)
    w = T.pesos_amostras(T.Dados(np.zeros((len(y), 63), np.float32), y, fonte))
    por_letra = np.bincount(y, weights=w)
    assert np.allclose(por_letra, 1 / 26)


def test_carrega_e_normaliza_com_proporcao_padrao(base):
    escrever_fonte(base, "larissa", 2)
    escrever_fonte(base, "gabiru420", 2, proporcao=np.nan)  # proporção desconhecida: usa a padrão
    d = T.carregar(base, ("larissa", "gabiru420"))
    assert d.x.shape == (2 * 2 * 26, 63) and np.isfinite(d.x).all()
    assert set(d.fonte) == {"larissa", "gabiru420"}


def test_carga_recusa_npz_alterado(base):
    escrever_fonte(base, "larissa", 2)
    arquivo = saida_dir(base) / "larissa.npz"
    arquivo.write_bytes(arquivo.read_bytes() + b"x")
    with pytest.raises(RuntimeError, match="SHA-256"):
        T.carregar(base, ("larissa",))


def test_treina_avalia_e_salva(base):
    pytest.importorskip("torch")
    escrever_fonte(base, "larissa", 20, seed=1)
    escrever_fonte(base, "benchmarking", 20, seed=2)
    d = T.carregar(base, ("larissa", "benchmarking"))
    aval = T.avaliar(d, epocas=3, seed=0, log=lambda *_: None)
    assert set(aval["por_fonte"]) == {"larissa", "benchmarking"}
    assert min(r["acuracia_media_letras"] for r in aval["por_fonte"].values()) > 0.8
    modelo = T.treinar(d, epocas=2, seed=0)
    T.salvar(modelo, base / "m", {"classes": list(T.CLASSES)})
    meta = json.loads((base / "m" / "modelo.json").read_text(encoding="utf-8"))
    assert meta["sha256_pesos"] == sha256(base / "m" / "modelo.safetensors")
    assert not list((base / "m").glob("*.pt"))  # só safetensors, nada de pickle


def test_classificacao_igual_com_qualquer_mao(base):
    pytest.importorskip("torch")
    escrever_fonte(base, "larissa", 5)
    d = T.carregar(base, ("larissa",))
    modelo = T.treinar(d, epocas=1, seed=0, passos_por_epoca=5)
    from treino.mao import espelhar

    np.testing.assert_allclose(T.probabilidades(modelo, d.x), T.probabilidades(modelo, espelhar(d.x)), atol=1e-6)
