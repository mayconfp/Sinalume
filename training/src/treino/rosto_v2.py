"""Rosto v2 (docs/machine-learning.md): usar o rosto sem o modelo aprender a pessoa. Só GRU, perfil `cc-by`,
divisão do v3, 5 sementes, critério fixado no plano antes de qualquer resultado.

Variantes:
1. sem rosto (referência; o mesmo treino da fase 11);
2. rosto v2 (35 blendshapes e 3 ângulos da cabeça, menos a mediana do vídeo, mais as derivadas);
3. a 2 com ModDrop (p = 0,5) e a cabeça adversarial de sinalizador (inversão de gradiente), com λ_max
   escolhido na validação (semente 0) na grade {0,1; 0,3; 1,0};
4. a 3 partindo da GRU pré-treinada no Slovo.

Medidas: as do critério da fase 11 nos vídeos de teste do v3, acurácia por pessoa (4 de teste e 4 de
validação), treino x validação e o vazamento de identidade (um classificador de pessoa sobre as entradas
do rosto e sobre a representação da GRU). Os classificadores de pessoa não são salvos: só a métrica.

Saída em SINALUME_DATA_DIR/rosto-v2/: <variante>/semente-<n>/ (metricas.json, pesos e checkpoint),
lambda/<valor>/ (escolha do λ_max), pretreino/semente-<n>/, vazamento-entradas.json e relatorio.md.

Uso:
  python -m treino.rosto_v2 rodar --variante 1 --sementes 0 1 2 3 4 [--threads 2]
  python -m treino.rosto_v2 lambda [--threads 2]
  python -m treino.rosto_v2 pretreino --sementes 0 [--threads 2]
  python -m treino.rosto_v2 entradas
  python -m treino.rosto_v2 relatorio
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from treino import manifesto, slovo
from treino.aumento import com_aumento
from treino.config import data_dir, landmarks_dir
from treino.dados import Conjunto, carregar, carregar_divisao, ler_npz, ler_rosto_v2
from treino.fontes import AVISO_SLOVO, FONTES, PERFIS, licencas
from treino.landmarks import VERSAO_EXTRATOR, modelos
from treino.metricas import ACURACIA_V3, QUEDA_MAXIMA, TESTE_V3, criterio
from treino.modelos import (
    acuracia_balanceada,
    aplicar_limite,
    classes_de,
    escolher_limite,
    prever_proba,
    salvar_pesos,
    treinar_gru,
)
from treino.normalizar import N_ATRIBUTOS, N_QUADROS, VERSAO_NORMALIZACAO, VERSAO_ROSTO, SequenciaVazia, normalizar
from treino.rotulos import NENHUM
from treino.treinar import _limpar, indices, pct, sinais_por_base, tabela

PERFIL = "cc-by"
ORIGENS = (*PERFIS[PERFIL], "synae")
"""Fontes que os treinos desta etapa leem: o manifesto é conferido só nelas (o Slovo pode estar em extração)."""
P_MODDROP = 0.5
GRADE_LAMBDA = (0.1, 0.3, 1.0)
EMPATE_LAMBDA = 0.005
"""Diferença de acurácia de validação abaixo da qual há empate (0,5 ponto); decide o menor vazamento."""
PRE_EPOCAS, PRE_PACIENCIA = 60, 10
VALIDACAO_V3 = ("minds-11", "minds-12", "ifce-07", "ifce-09")
DOBRAS = 5

# Critério da seção 5 do plano (fixo antes de qualquer resultado).
PIOR_PESSOA_MAX_QUEDA = 0.02
DIFERENCA_TV_MAX_ALTA = 0.03
VAZAMENTO_MAX_ALTA = 0.10


@dataclass(frozen=True)
class Variante:
    nome: str
    rosto: bool
    moddrop: bool = False
    adversario: bool = False
    pretreino: bool = False
    p_moddrop: float = P_MODDROP
    rosto_estreito: int = 0
    ruido_rosto: float = 0.0


VARIANTES = {
    1: Variante("1-sem-rosto", False),
    2: Variante("2-rosto-relativo", True),
    3: Variante("3-moddrop-adversario", True, moddrop=True, adversario=True),
    4: Variante("4-pretreino-slovo", True, moddrop=True, adversario=True, pretreino=True),
    # docs/machine-learning.md, frente B3: ramo do rosto estreito (8 dimensões), ruído e ModDrop com p = 0,7.
    5: Variante("b3-rosto-estreito", True, moddrop=True, adversario=True, p_moddrop=0.7, rosto_estreito=8, ruido_rosto=0.1),
}


def raiz(base: Path) -> Path:
    return base / "rosto-v2"


# --- Dados -------------------------------------------------------------------------------------------


@dataclass
class Dados:
    conjs: dict[str, Conjunto]
    classes: list[str]
    listed: dict[str, str]
    divisao: dict
    rosto: bool


def preparar(base: Path, rosto: bool, log=print) -> Dados:
    listed = manifesto.conferir(base, origens=ORIGENS)
    divisao = carregar_divisao()
    conjs = carregar(base, list(listed), divisao, rosto=rosto, fontes=set(PERFIS[PERFIL]), rosto_versao=2)
    classes = classes_de(conjs["treino"].y)
    for nome in ("validacao", "teste", "externo"):
        fora = set(conjs[nome].y) - set(classes)
        if fora:
            raise ValueError(f"sinais em {nome} que não estão no treino: {sorted(fora)}")
    log(
        f"{PERFIL}{' com rosto v2' if rosto else ''}: treino {len(conjs['treino'])}, validação "
        f"{len(conjs['validacao'])}, teste {len(conjs['teste'])}, externo {len(conjs['externo'])}; {len(classes)} classes"
    )
    return Dados(conjs, classes, listed, divisao, rosto)


def ids(rotulos: list[str]) -> tuple[np.ndarray, list[str]]:
    nomes = sorted(set(rotulos))
    pos = {n: i for i, n in enumerate(nomes)}
    return np.array([pos[r] for r in rotulos], dtype=np.int64), nomes


# --- Vazamento de identidade ---------------------------------------------------------------------------


def acuracia_pessoa(feats: np.ndarray, pessoas: np.ndarray, seed: int = 0) -> float:
    """Acurácia balanceada de uma regressão logística que adivinha a pessoa, em validação cruzada de
    DOBRAS dobras por amostra, estratificada por pessoa. O classificador não é guardado."""
    skf = StratifiedKFold(n_splits=DOBRAS, shuffle=True, random_state=seed)
    pred = np.empty_like(pessoas)
    for tr, te in skf.split(feats, pessoas):
        clf = make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000))
        clf.fit(feats[tr], pessoas[tr])
        pred[te] = clf.predict(feats[te])
    n = int(pessoas.max()) + 1
    return acuracia_balanceada(pessoas, pred, n)


def estatisticas(x: np.ndarray) -> np.ndarray:
    """(N, T, F) → média e desvio no tempo (N, 2F)."""
    return np.concatenate([x.mean(1), x.std(1)], axis=1)


def amostras_de_pessoa(tr: Conjunto) -> np.ndarray:
    """Índices das amostras de sinal do treino (os 13 sinalizadores), sem o "nenhum sinal"."""
    return np.array([i for i, y in enumerate(tr.y) if y != NENHUM], dtype=np.int64)


@torch.no_grad()
def representacao(modelo, x: np.ndarray) -> np.ndarray:
    modelo.eval()
    return modelo.representacao(torch.from_numpy(x)).numpy()


def vazamento_entradas(base: Path, log=print) -> dict:
    """4a: quanto da pessoa as features carregam (independe do treino): rosto cru do v3 (53), rosto v2
    (77) e, para comparar, mãos e corpo (101)."""
    divisao = carregar_divisao()
    listed = manifesto.conferir(base, origens=ORIGENS)
    cru = carregar(base, list(listed), divisao, rosto=True, fontes=set(PERFIS[PERFIL]), rosto_versao=1, repouso=False)
    v2 = carregar(base, list(listed), divisao, rosto=True, fontes=set(PERFIS[PERFIL]), rosto_versao=2, repouso=False)
    out = {}
    for nome, conj, cols in (
        ("maos_corpo_101", cru["treino"], slice(0, N_ATRIBUTOS)),
        ("rosto_cru_53", cru["treino"], slice(N_ATRIBUTOS, None)),
        ("rosto_v2_77", v2["treino"], slice(N_ATRIBUTOS, None)),
    ):
        idx = amostras_de_pessoa(conj)
        pessoas, nomes = ids([conj.sinalizador[i] for i in idx])
        feats = estatisticas(conj.matriz()[idx][:, :, cols])
        out[nome] = {"acuracia_balanceada": acuracia_pessoa(feats, pessoas), "acaso": 1 / len(nomes), "pessoas": len(nomes),
                     "amostras": int(len(idx))}
        log(f"vazamento pelas entradas, {nome}: {pct(out[nome]['acuracia_balanceada'])} (acaso {pct(1 / len(nomes))})")
    (raiz(base) / "vazamento-entradas.json").parent.mkdir(parents=True, exist_ok=True)
    (raiz(base) / "vazamento-entradas.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


# --- Execução de uma variante -------------------------------------------------------------------------


def executar(
    d: Dados, v: Variante, seed: int, saida: Path, lambda_max: float | None = None, inicial=None, log=print
) -> dict:
    inicio = time.time()
    tr, va, te, ext = (d.conjs[g] for g in ("treino", "validacao", "teste", "externo"))
    classes, n = d.classes, len(d.classes)
    idx_nenhum = classes.index(NENHUM)
    y_tr, y_va, y_te = indices(tr, classes), indices(va, classes), indices(te, classes)
    x_tr, x_va, x_te = tr.matriz(), va.matriz(), te.matriz()
    x_tr_a, y_tr_a = com_aumento(x_tr, y_tr, tr.parada, tr.todos_os_moldes(), seed)
    s_ids, s_nomes = ids(tr.sinalizador)
    s_tr_a = np.concatenate([s_ids, s_ids])  # as cópias aumentadas vêm na mesma ordem

    gru = treinar_gru(
        x_tr_a, y_tr_a, x_va, y_va, n, seed=seed, checkpoint=saida / "checkpoint", retomar=True, log=log,
        rosto_inicio=N_ATRIBUTOS if v.rosto else None,
        p_moddrop=v.p_moddrop if v.moddrop else 0.0,
        rosto_estreito=v.rosto_estreito,
        ruido_rosto=v.ruido_rosto,
        sinalizadores=s_tr_a if v.adversario else None,
        lambda_max=lambda_max if v.adversario else 0.0,
        inicial=inicial,
    )
    lim = escolher_limite(prever_proba(gru, x_va), y_va, idx_nenhum, n)
    pred = aplicar_limite(prever_proba(gru, x_te), lim, idx_nenhum)
    pred_va = aplicar_limite(prever_proba(gru, x_va), lim, idx_nenhum)

    sinais = y_te != idx_nenhum
    pessoa_te, origem_te = np.array(te.sinalizador), np.array(te.origem)
    base_de = sinais_por_base(tr, classes)
    mask_v3 = sinais & np.isin(pessoa_te, TESTE_V3) & np.isin(origem_te, ["minds", "ifce"])
    crit = criterio(y_te, pred, classes, base_de, mask_v3)

    por_pessoa = {p: float((pred[mask_v3 & (pessoa_te == p)] == y_te[mask_v3 & (pessoa_te == p)]).mean()) for p in TESTE_V3}
    s_va, pessoa_va = y_va != idx_nenhum, np.array(va.sinalizador)
    for p in VALIDACAO_V3:
        m = s_va & (pessoa_va == p)
        por_pessoa[p] = float((pred_va[m] == y_va[m]).mean()) if m.any() else float("nan")

    s_tr = y_tr != idx_nenhum
    acc_tr = float((prever_proba(gru, x_tr[s_tr]).argmax(1) == y_tr[s_tr]).mean())
    acc_va = float((prever_proba(gru, x_va[s_va]).argmax(1) == y_va[s_va]).mean())

    # 4b: vazamento pela representação, nas amostras de sinal dos sinalizadores do treino.
    idx = amostras_de_pessoa(tr)
    pessoas, _ = ids([tr.sinalizador[i] for i in idx])
    xs = x_tr[idx]
    vaz = {"entrada_inteira": acuracia_pessoa(representacao(gru, xs), pessoas)}
    if v.rosto:
        so_rosto = xs.copy()
        so_rosto[:, :, :N_ATRIBUTOS] = 0
        vaz["so_rosto"] = acuracia_pessoa(representacao(gru, so_rosto), pessoas)
    vaz["acaso"] = 1 / int(pessoas.max() + 1)

    synae = []
    if len(ext):
        y_ext = indices(ext, classes)
        p_ext = aplicar_limite(prever_proba(gru, ext.matriz()), lim, idx_nenhum)
        synae = [{"video": ext.video[i], "real": ext.y[i], "previsto": classes[p_ext[i]], "acertou": bool(p_ext[i] == y_ext[i])}
                 for i in range(len(ext))]

    fontes = list(PERFIS[PERFIL]) + (["slovo"] if v.pretreino else [])
    metadados = {
        "classes": classes, "nenhum": NENHUM, "limite_confianca": lim, "n_quadros": N_QUADROS,
        "n_atributos": int(x_tr.shape[2]), "rosto": v.rosto, "versao_rosto": VERSAO_ROSTO if v.rosto else None,
        "versao_extrator": VERSAO_EXTRATOR, "versao_normalizacao": VERSAO_NORMALIZACAO,
        "modelos_mediapipe": {m.nome: m.sha256 for m in modelos().values()},
        "manifesto_sha256": manifesto.resumo(d.listed), "seed": seed, "perfil": PERFIL, "variante": v.nome,
        "fontes": fontes,
        "licencas": licencas(PERFIL) + ([{"nome": FONTES["slovo"].nome, "licenca": FONTES["slovo"].licenca,
                                          "registro": FONTES["slovo"].registro}] if v.pretreino else []),
        "aviso_slovo": AVISO_SLOVO if v.pretreino else None, "compartilhar_igual": v.pretreino,
        "p_moddrop": v.p_moddrop if v.moddrop else 0.0, "lambda_max": lambda_max if v.adversario else None,
        "rosto_estreito": v.rosto_estreito or None, "ruido_rosto": v.ruido_rosto or None,
        "sinalizadores_adversario": s_nomes if v.adversario else None,
    }
    salvar_pesos(gru, saida, metadados)
    metricas = {
        "variante": v.nome, "seed": seed, "limite": lim, "lambda_max": lambda_max if v.adversario else None,
        "criterio": crit, "por_pessoa": por_pessoa,
        "treino_vs_validacao": {"treino": acc_tr, "validacao": acc_va},
        "validacao_balanceada": acuracia_balanceada(y_va, prever_proba(gru, x_va).argmax(1), n),
        "vazamento_representacao": vaz, "synae": synae, "tempo_s": round(time.time() - inicio, 1),
    }
    (saida / "metricas.json").write_text(json.dumps(_limpar(metricas), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"{v.nome} semente {seed}: acurácia {pct(crit['acuracia'])}, F1 {pct(crit['f1_macro'])}, outra base "
        f"{pct(crit['outra_base'])}, treino−validação {pct(acc_tr - acc_va)}, vazamento {pct(vaz['entrada_inteira'])}"
        + (f" / só rosto {pct(vaz['so_rosto'])}" if "so_rosto" in vaz else ""))
    return metricas


def ler_lambda(base: Path) -> float:
    f = raiz(base) / "lambda" / "escolha.json"
    if not f.exists():
        raise RuntimeError("λ_max ainda não escolhido: rode `python -m treino.rosto_v2 lambda` antes")
    return float(json.loads(f.read_text(encoding="utf-8"))["lambda_max"])


def escolher_lambda(base: Path, log=print) -> float:
    """Variante 3 com a semente 0 para cada λ_max da grade; vence a maior acurácia balanceada de validação;
    empate (< 0,5 ponto): o menor vazamento pela representação."""
    d = preparar(base, rosto=True, log=log)
    res = []
    for lam in GRADE_LAMBDA:
        pasta = raiz(base) / "lambda" / f"{lam:g}"
        f = pasta / "metricas.json"
        m = json.loads(f.read_text(encoding="utf-8")) if f.exists() else executar(d, VARIANTES[3], 0, pasta, lam, log=log)
        res.append((lam, m["validacao_balanceada"], m["vazamento_representacao"]["entrada_inteira"]))
    melhor = max(r[1] for r in res)
    empatados = [r for r in res if melhor - r[1] < EMPATE_LAMBDA]
    escolhido = min(empatados, key=lambda r: (r[2], r[0]))[0]
    (raiz(base) / "lambda" / "escolha.json").write_text(
        json.dumps({"lambda_max": escolhido, "grade": [{"lambda_max": a, "validacao": b, "vazamento": c} for a, b, c in res]},
                   indent=1) + "\n", encoding="utf-8")
    log(f"λ_max escolhido: {escolhido} ({res})")
    return escolhido


# --- Pré-treino no Slovo (variante 4) ------------------------------------------------------------------


def dados_slovo(base: Path, log=print) -> dict[str, np.ndarray]:
    """Matrizes do Slovo (1.000 sinais; sem o no_event) com o rosto v2, guardadas em cache pelo resumo do
    manifesto. Validação por pessoa (treino.slovo.validacao_por_pessoa)."""
    listed = {r: h for r, h in manifesto.conferir(base).items() if r.startswith("slovo/")}
    if not listed:
        raise RuntimeError("Slovo ainda não extraído")
    chave = manifesto.resumo(listed)[:16]
    cache = raiz(base) / "pretreino" / f"slovo-{chave}.npz"
    if cache.exists():
        with np.load(cache, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}
    linhas = slovo.ler_anotacoes(base / "slovo" / slovo.SLOVO_ZIP)
    val = slovo.validacao_por_pessoa(linhas)
    xs, ys, ss = [], [], []
    for rel in sorted(listed):
        path = landmarks_dir(base) / rel
        pontos, tempo, w, h, meta = ler_npz(path)
        try:
            xs.append(normalizar(pontos, w, h, tempo, extra=ler_rosto_v2(path, tempo)))
        except SequenciaVazia:
            continue
        ys.append(meta["sinal"])
        ss.append(meta["sinalizador"])
    y, sinais = ids(ys)
    s, pessoas = ids(ss)
    e_val = np.array([p in val for p in ss])
    out = {"x": np.stack(xs).astype(np.float32), "y": y, "s": s, "val": e_val,
           "sinais": np.array(sinais), "pessoas": np.array(pessoas)}
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez(cache, **out)
    log(f"Slovo: {len(y)} amostras, {len(sinais)} sinais, {len(pessoas)} pessoas; validação {int(e_val.sum())} amostras")
    return out


def pretreinar(base: Path, seed: int, lambda_max: float, log=print) -> dict[str, torch.Tensor]:
    pasta = raiz(base) / "pretreino" / f"semente-{seed}"
    from safetensors.torch import load_file

    if (pasta / "modelo.safetensors").exists():
        return load_file(pasta / "modelo.safetensors")
    d = dados_slovo(base, log)
    tr, va = ~d["val"], d["val"]
    s_tr, _ = ids([str(p) for p in d["s"][tr]])  # índices contínuos só das pessoas do treino
    n = len(d["sinais"])
    gru = treinar_gru(
        d["x"][tr], d["y"][tr], d["x"][va], d["y"][va], n, seed=seed, epocas=PRE_EPOCAS, paciencia=PRE_PACIENCIA,
        log=log, checkpoint=pasta / "checkpoint", retomar=True, rosto_inicio=N_ATRIBUTOS, p_moddrop=P_MODDROP,
        sinalizadores=s_tr, lambda_max=lambda_max,
    )
    salvar_pesos(gru, pasta, {"pretreino": "slovo", "seed": seed, "lambda_max": lambda_max, "p_moddrop": P_MODDROP,
                              "fontes": ["slovo"], "aviso_slovo": AVISO_SLOVO, "compartilhar_igual": True,
                              "n_sinais": n, "versao_rosto": VERSAO_ROSTO})
    return {k: v.detach().clone() for k, v in gru.state_dict().items()}


# --- Relatório e critério ------------------------------------------------------------------------------


def ler_variante(base: Path, v: Variante, sementes: int = 5) -> list[dict]:
    out = []
    for s in range(sementes):
        f = raiz(base) / v.nome / f"semente-{s}" / "metricas.json"
        if f.exists():
            out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


def resumo_variante(runs: list[dict]) -> dict:
    def m(xs):
        v = np.array([np.nan if x is None else x for x in xs], dtype=float)
        return float(np.nanmean(v)) if (~np.isnan(v)).any() else float("nan")

    pessoas = sorted(runs[0]["por_pessoa"])
    por_pessoa = {p: m([r["por_pessoa"][p] for r in runs]) for p in pessoas}
    return {
        "sementes": len(runs),
        "acuracia": m([r["criterio"]["acuracia"] for r in runs]),
        "f1": m([r["criterio"]["f1_macro"] for r in runs]),
        "outra_base": m([r["criterio"]["outra_base"] for r in runs]),
        "por_pessoa": por_pessoa,
        "pior_pessoa": min(por_pessoa.values()),
        "diferenca_tv": m([r["treino_vs_validacao"]["treino"] - r["treino_vs_validacao"]["validacao"] for r in runs]),
        "vazamento_inteira": m([r["vazamento_representacao"]["entrada_inteira"] for r in runs]),
        "vazamento_so_rosto": m([r["vazamento_representacao"].get("so_rosto") for r in runs]),
        "synae": sum(s["acertou"] for r in runs for s in r["synae"]),
        "synae_total": sum(len(r["synae"]) for r in runs),
        "desvio_acuracia": float(np.std([r["criterio"]["acuracia"] for r in runs])),
    }


def avaliar(ref: dict, r: dict) -> list[tuple[str, bool]]:
    """Os 6 itens do critério da seção 5 (todos têm de passar)."""
    return [
        ("acurácia ≥ variante 1 e ≥ 81,4%", r["acuracia"] >= ref["acuracia"] and r["acuracia"] >= ACURACIA_V3 - QUEDA_MAXIMA),
        ("F1 macro ≥ variante 1", r["f1"] >= ref["f1"]),
        ("erros em outra base ≤ variante 1", r["outra_base"] <= ref["outra_base"]),
        ("pior pessoa ≥ pior da variante 1 − 2 pontos", r["pior_pessoa"] >= ref["pior_pessoa"] - PIOR_PESSOA_MAX_QUEDA),
        ("treino−validação ≤ variante 1 + 3 pontos", r["diferenca_tv"] <= ref["diferenca_tv"] + DIFERENCA_TV_MAX_ALTA),
        ("vazamento só pelo rosto ≤ vazamento da variante 1 (entrada inteira) + 10 pontos",
         r["vazamento_so_rosto"] <= ref["vazamento_inteira"] + VAZAMENTO_MAX_ALTA),
    ]


def relatorio(base: Path) -> str:
    res = {k: ler_variante(base, v) for k, v in VARIANTES.items()}
    resumos = {k: resumo_variante(r) for k, r in res.items() if r}
    partes = [
        "# Rosto v2: resultado (docs/machine-learning.md)\n",
        "GRU, perfil `cc-by`, divisão do v3. Médias das sementes; vídeos de teste do v3 (minds-02, minds-07, "
        "ifce-02, ifce-04), só sinais, 30 classes, com limite de confiança.\n",
    ]
    linhas = []
    for k, s in resumos.items():
        linhas.append([VARIANTES[k].nome, s["sementes"], f"{pct(s['acuracia'])} ± {pct(s['desvio_acuracia'])}", pct(s["f1"]),
                       pct(s["outra_base"]), pct(s["pior_pessoa"]), f"{100 * s['diferenca_tv']:.1f}",
                       pct(s["vazamento_inteira"]), pct(s["vazamento_so_rosto"]), f"{s['synae']} de {s['synae_total']}"])
    partes.append(tabela(["variante", "sementes", "acurácia", "F1 macro", "outra base", "pior pessoa",
                          "treino−validação (pontos)", "vazamento (entrada inteira)", "vazamento (só rosto)", "Synae"], linhas))
    if resumos:
        pessoas = list(next(iter(resumos.values()))["por_pessoa"])
        partes += ["\n## Acurácia por pessoa (4 de teste e 4 de validação)\n",
                   tabela(["variante"] + pessoas, [[VARIANTES[k].nome] + [pct(s["por_pessoa"][p]) for p in pessoas]
                                                   for k, s in resumos.items()])]
    f = raiz(base) / "vazamento-entradas.json"
    if f.exists():
        e = json.loads(f.read_text(encoding="utf-8"))
        partes += ["\n## Vazamento pelas entradas (4a; 13 sinalizadores do treino, 5 dobras)\n",
                   tabela(["entradas", "acurácia balanceada", "acaso"], [[k, pct(v["acuracia_balanceada"]), pct(v["acaso"])] for k, v in e.items()])]
    f = raiz(base) / "lambda" / "escolha.json"
    if f.exists():
        e = json.loads(f.read_text(encoding="utf-8"))
        partes += [f"\n## Escolha do λ_max (validação, semente 0): {e['lambda_max']}\n",
                   tabela(["λ_max", "validação balanceada", "vazamento"], [[g["lambda_max"], pct(g["validacao"]), pct(g["vazamento"])] for g in e["grade"]])]
    if 1 in resumos:
        partes.append("\n## Critério (seção 5; todos os itens)\n")
        adotada = None
        for k in sorted(k for k in resumos if k != 1):
            if k not in resumos:
                continue
            itens = avaliar(resumos[1], resumos[k])
            ok = all(p for _, p in itens)
            partes.append(f"- **{VARIANTES[k].nome}: {'passou' if ok else 'não passou'}** — "
                          + "; ".join(f"{t}: {'sim' if p else 'não'}" for t, p in itens))
            if ok and adotada is None:
                adotada = VARIANTES[k].nome
        partes.append(f"\n**Adotada: {adotada or 'nenhuma; o rosto continua fora e o v3 segue como referência'}.**")
    return "\n".join(partes) + "\n"


# --- CLI -----------------------------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.rosto_v2")
    parser.add_argument("acao", choices=["rodar", "lambda", "pretreino", "entradas", "relatorio"])
    parser.add_argument("--variante", type=int, choices=sorted(VARIANTES))
    parser.add_argument("--sementes", type=int, nargs="*", default=[0, 1, 2, 3, 4])
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args(argv)
    torch.set_num_threads(args.threads)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # o console do Windows (cp1252) não tem "−"
    base = data_dir()
    log = lambda m: print(m, flush=True)  # noqa: E731
    if args.acao == "entradas":
        vazamento_entradas(base, log)
    elif args.acao == "lambda":
        escolher_lambda(base, log)
    elif args.acao == "pretreino":
        lam = ler_lambda(base)
        for s in args.sementes:
            pretreinar(base, s, lam, log)
    elif args.acao == "rodar":
        if args.variante is None:
            parser.error("rodar precisa de --variante")
        v = VARIANTES[args.variante]
        lam = ler_lambda(base) if v.adversario else None
        d = preparar(base, v.rosto, log)
        for s in args.sementes:
            saida = raiz(base) / v.nome / f"semente-{s}"
            if (saida / "metricas.json").exists():
                continue
            inicial = pretreinar(base, s, lam, log) if v.pretreino else None
            executar(d, v, s, saida, lam, inicial, log)
    texto = relatorio(base)
    (raiz(base) / "relatorio.md").parent.mkdir(parents=True, exist_ok=True)
    (raiz(base) / "relatorio.md").write_text(texto, encoding="utf-8")
    if args.acao == "relatorio":
        print(texto)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
