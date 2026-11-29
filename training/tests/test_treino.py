import json
import subprocess

import numpy as np
import pytest
import torch

from tests.conftest import ExtratorFalso, pontos_sinteticos
from treino import manifesto, webcam
from treino.config import REPO_ROOT, TRAINING_ROOT, landmarks_dir
from treino.dados import carregar, carregar_divisao, grupo_de
from treino.extrair import salvar
from treino.landmarks import Sequencia
from treino.modelos import (
    ClassificadorGRU,
    aplicar_limite,
    carregar_pesos,
    escolher_limite,
    prever_proba,
    salvar_pesos,
    treinar_gru,
    treinar_rf,
)
from treino.normalizar import N_ATRIBUTOS, N_QUADROS, normalizar, trechos_sem_maos
from treino.rotulos import NENHUM, Amostra

# --- Normalização ------------------------------------------------------------------------------------


def test_normalizacao_formato_e_invariancia_a_posicao_e_tamanho():
    p = pontos_sinteticos()
    x = normalizar(p, 640, 480)
    assert x.shape == (N_QUADROS, N_ATRIBUTOS) and x.dtype == np.float32
    # A mesma pessoa mais perto da câmera (escala 1.5) e deslocada: mesmo resultado.
    p2 = p.copy()
    p2[:, :, :2] = p2[:, :, :2] * 1.5 - 0.2
    assert np.allclose(normalizar(p2, 640, 480), x, atol=1e-4)


def test_normalizacao_recorta_o_repouso_e_marca_ausencias():
    p = pontos_sinteticos(t=60, maos_de=20, maos_ate=40)
    x = normalizar(p, 640, 480)
    # Depois do recorte, só os quadros de margem (MARGEM = 2, nas pontas) ficam sem mãos.
    assert (x[3:-3, -2:] == 1).all()
    assert (x[0, -2:] == 0).all() and (x[-1, -2:] == 0).all()
    trechos = trechos_sem_maos(p, 640, 480)
    assert [(t.start, t.stop) for t in trechos] == [(0, 18), (42, 60)]
    repouso = normalizar(p[trechos[0]], 640, 480, recortar=False)
    assert (repouso[:, -2:] == 0).all()


def test_sequencia_so_com_nan_nao_quebra():
    x = normalizar(np.full((5, 49, 3), np.nan, np.float32), 640, 480)
    assert np.isfinite(x).all()


# --- Divisão -----------------------------------------------------------------------------------------


def test_divisao_versionada_sem_sobreposicao_e_sem_3_e_9_no_teste():
    d = carregar_divisao()
    grupos = [set(d[g]) for g in ("treino", "validacao", "teste")]
    assert not (grupos[0] & grupos[1] or grupos[0] & grupos[2] or grupos[1] & grupos[2])
    assert {"minds-03", "minds-09"}.isdisjoint(d["teste"])
    assert set().union(*grupos) == (
        {f"minds-{i:02d}" for i in range(1, 13)} | {f"ifce-{i:02d}" for i in range(1, 10)} | {f"eqt-0{i}" for i in range(1, 6)}
    )
    # Fase 9: EQT 3/1/1; os testes do MINDS e do IFCE continuam os do v3 (critério da fase 11).
    assert {"eqt-01", "eqt-03", "eqt-04"} <= grupos[0] and "eqt-05" in grupos[1] and "eqt-02" in grupos[2]
    assert {s for s in d["teste"] if not s.startswith("eqt")} == {"minds-02", "minds-07", "ifce-02", "ifce-04"}
    assert set(d["externo"]) == {"synae-01", "synae-02"} and not set(d["externo"]) & set().union(*grupos)


def test_divisao_com_sinalizador_repetido_e_recusada(tmp_path):
    path = tmp_path / "d.json"
    path.write_text(json.dumps({"treino": ["minds-01"], "validacao": [], "teste": ["minds-01"]}), encoding="utf-8")
    with pytest.raises(ValueError, match="minds-01"):
        carregar_divisao(path)


def test_webcam_sinais_so_avaliacao_e_nenhum_por_sessao():
    d = carregar_divisao()
    assert grupo_de({"origem": "webcam", "sinal": "AZUL", "detalhe": "sessao-1-azul-01"}, d) == "webcam_sinais"
    assert grupo_de({"origem": "webcam", "sinal": NENHUM, "detalhe": "sessao-1-_nenhum-01"}, d) == "treino"
    assert grupo_de({"origem": "webcam", "sinal": NENHUM, "detalhe": "sessao-3-_nenhum-01"}, d) == "teste"


# --- Modelos -----------------------------------------------------------------------------------------


def dados_falsos(n_por_classe=12, classes=3, seed=0):
    rng = np.random.default_rng(seed)
    x, y = [], []
    for c in range(classes):
        centro = rng.normal(0, 1, N_ATRIBUTOS)
        for _ in range(n_por_classe):
            x.append((centro + 0.1 * rng.normal(0, 1, (N_QUADROS, N_ATRIBUTOS))).astype(np.float32))
            y.append(c)
    return np.stack(x), np.array(y)


def test_rf_e_gru_aprendem_dados_separaveis():
    x, y = dados_falsos()
    assert (treinar_rf(x, y).predict(__import__("treino.modelos", fromlist=["x"]).atributos_rf(x)) == y).mean() > 0.9
    gru = treinar_gru(x, y, x, y, 3, epocas=30, paciencia=30, log=lambda *_: None)
    assert (prever_proba(gru, x).argmax(1) == y).mean() > 0.9


def test_limite_escolhido_e_aplicado():
    proba = np.array([[0.9, 0.1, 0.0], [0.4, 0.35, 0.25], [0.2, 0.7, 0.1]])
    y = np.array([0, 2, 1])  # a amostra do meio é "nenhum" (índice 2) com confiança baixa
    lim = escolher_limite(proba, y, idx_nenhum=2, n_classes=3)
    assert 0.4 < lim <= 0.7
    assert list(aplicar_limite(proba, lim, 2)) == [0, 2, 1]


def test_pesos_em_safetensors_recarregam_igual_e_checksum_confere(tmp_path):
    torch.manual_seed(0)
    modelo = ClassificadorGRU(4).eval()
    x = np.random.default_rng(0).normal(size=(3, N_QUADROS, N_ATRIBUTOS)).astype(np.float32)
    salvar_pesos(modelo, tmp_path, {"classes": ["A", "B", "C", NENHUM]})
    recarregado, meta = carregar_pesos(tmp_path)
    assert meta["classes"][-1] == NENHUM
    assert np.allclose(prever_proba(modelo, x), prever_proba(recarregado, x), atol=1e-6)
    pesos = tmp_path / "modelo.safetensors"
    pesos.write_bytes(pesos.read_bytes()[:-1] + b"\x00")
    with pytest.raises(ValueError, match="checksum"):
        carregar_pesos(tmp_path)


def test_carregar_junta_repouso_como_nenhum(base):
    for pessoa, grupo in (("minds-01", "treino"), ("minds-02", "teste")):
        a = Amostra("minds", "AZUL", pessoa, "rep1")
        dest = landmarks_dir(base) / "minds" / pessoa / "AZUL_rep1.npz"
        salvar(dest, Sequencia(pontos_sinteticos(60, 20, 40), np.arange(60), 640, 480), a, "x.mp4")
        manifesto.registrar(base, dest)
    conjs = carregar(base, list(manifesto.conferir(base)), carregar_divisao())
    assert conjs["treino"].y == ["AZUL", NENHUM, NENHUM]
    assert conjs["teste"].origem == ["minds", "minds-repouso", "minds-repouso"]


# --- Webcam ------------------------------------------------------------------------------------------


def test_webcam_grava_so_landmarks(base, monkeypatch):
    escritos = []
    original_open = open

    def open_vigiado(file, mode="r", *args, **kwargs):
        if any(c in mode for c in "wax"):
            escritos.append(str(file))
        return original_open(file, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", open_vigiado)
    rgb = np.zeros((480, 640, 3), np.uint8)
    salvos = webcam.gravar(
        base,
        sessao=1,
        rotulos=[NENHUM, "AZUL"],
        tomadas=2,
        segundos=1,
        dispositivo="falso",
        capturar_fn=lambda *_: [(rgb, i * 33) for i in range(30)],
        extrator_fn=ExtratorFalso,
        pausa=lambda _: None,
    )
    assert len(salvos) == 4
    arquivos = [p for p in base.rglob("*") if p.is_file()]
    assert {p.suffix for p in arquivos} == {".npz", ".sha256"}  # landmarks e manifesto, nenhum vídeo
    assert not any(e.endswith((".mp4", ".avi", ".webm", ".mkv")) for e in escritos)
    assert all("webcam-01" in str(p) for p in salvos)


def test_webcam_sem_consentimento_nao_grava(base):
    with pytest.raises(SystemExit):
        webcam.garantir_consentimento(landmarks_dir(base) / "webcam", perguntar=lambda _: "não")
    assert not (landmarks_dir(base) / "webcam" / webcam.CONSENTIMENTO).exists()
    webcam.garantir_consentimento(landmarks_dir(base) / "webcam", perguntar=lambda _: "sim")
    assert (landmarks_dir(base) / "webcam" / webcam.CONSENTIMENTO).exists()


# --- Repositório -------------------------------------------------------------------------------------


def test_nenhum_dado_de_treino_versionado():
    saida = subprocess.run(
        ["git", "ls-files", "training"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    proibidos = [f for f in saida if f.endswith((".npz", ".mp4", ".zip", ".safetensors", ".task", ".pt", ".pkl"))]
    assert proibidos == []


def test_gitignore_bloqueia_dados_em_training():
    for nome in ("training/x.npz", "training/x.mp4", "training/x.zip", "training/x.task"):
        r = subprocess.run(["git", "check-ignore", "-q", nome], cwd=REPO_ROOT)
        assert r.returncode == 0, f"{nome} não está no .gitignore"


def test_torch_do_indice_de_cpu_e_auditado_no_ci():
    import re
    import tomllib

    proj = tomllib.loads((TRAINING_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    torch_dep = next(d for d in proj["project"]["dependencies"] if d.startswith("torch=="))
    assert proj["tool"]["uv"]["sources"]["torch"] == {"index": "pytorch-cpu"}
    index = next(i for i in proj["tool"]["uv"]["index"] if i["name"] == "pytorch-cpu")
    assert index["url"] == "https://download.pytorch.org/whl/cpu" and index["explicit"] is True
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(rf'echo "{re.escape(torch_dep)}"', ci), "a auditoria do torch no CI usa outra versão"


def test_mapas_e_divisao_versionados_existem():
    for rel in ("rotulos/ifce.json", "rotulos/minds.json", "divisao.json", "checksums/mediapipe.sha256"):
        assert (TRAINING_ROOT / rel).is_file(), rel
