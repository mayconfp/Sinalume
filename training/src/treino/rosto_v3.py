"""Rosto v3, frente B (docs/machine-learning.md): o rosto no reconhecimento de sinais sem poder piorar.

Escolha pela GRU deixando uma pessoa de fora (LOSO) nas 17 pessoas de treino e validação do `cc-by`
(semente 0). Em cada dobra, duas outras pessoas (a próxima do MINDS e a próxima do IFCE, em ordem
alfabética circular) são a validação interna (parada antecipada e limite de confiança); o treino é o
resto. Em cada dobra são treinados três modelos:
- `maos`: sem rosto (variante 1 do rosto v2);
- `rosto`: rosto v2 com ModDrop e adversário (variante 3, λ_max do rosto v2);
- `estreito`: B3, ramo do rosto de 8 dimensões, ruído 0,1 e ModDrop 0,7.

Configurações comparadas na pessoa de fora (só sinais, com o limite escolhido na validação interna):
- `maos` (= peso 0: o rosto não entra);
- B1 `fusao-<w>`: log p = (1 − w)·log p_maos + w·log p_rosto, w ∈ {0,1; 0,2; 0,3; 0,5};
- B2 `portao-<τ>`: o modelo com rosto só quando a confiança do modelo sem rosto fica abaixo de τ,
  τ ∈ {0,5; 0,7; 0,9};
- B3 `estreito`.
Vence a maior média por pessoa; no empate (< 0,5 ponto), a mais simples, na ordem acima.

Teste final (uma vez, 5 sementes, nas 4 pessoas de teste do v3), com o critério da seção 5 do rosto v2:
- B1 e B2 combinam os modelos já treinados das variantes 1 e 3 do rosto v2 (mesma divisão);
- B3 é a variante 5 do rosto v2 (`python -m treino.rosto_v2 rodar --variante 5`).

Uso:
  python -m treino.rosto_v3 loso [--pessoas minds-01 ...] [--threads 1]
  python -m treino.rosto_v3 escolher
  python -m treino.rosto_v3 final
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch

from treino import rosto_v2
from treino.aumento import com_aumento
from treino.config import data_dir
from treino.dados import Conjunto
from treino.metricas import TESTE_V3, criterio
from treino.modelos import (
    aplicar_limite,
    carregar_pesos,
    escolher_limite,
    prever_proba,
    treinar_gru,
)
from treino.normalizar import N_ATRIBUTOS
from treino.rotulos import NENHUM
from treino.treinar import _limpar, indices, pct, sinais_por_base, tabela

GRADE_W = (0.1, 0.2, 0.3, 0.5)
GRADE_TAU = (0.5, 0.7, 0.9)
EMPATE = 0.005
SEMENTE_LOSO = 0
TIPOS = ("maos", "rosto", "estreito")


def raiz(base: Path) -> Path:
    return base / "rosto-v3"


def configs() -> list[str]:
    """Na ordem de simplicidade (o desempate escolhe a primeira)."""
    return ["maos"] + [f"fusao-{w:g}" for w in GRADE_W] + [f"portao-{t:g}" for t in GRADE_TAU] + ["estreito"]


# --- Combinação das probabilidades ---------------------------------------------------------------------


def fundir(p_maos: np.ndarray, p_rosto: np.ndarray, w: float) -> np.ndarray:
    """Média ponderada dos logs, renormalizada (w = 0: só as mãos)."""
    eps = 1e-9
    z = (1 - w) * np.log(p_maos + eps) + w * np.log(p_rosto + eps)
    z -= z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)


def portao(p_maos: np.ndarray, p_rosto: np.ndarray, tau: float) -> np.ndarray:
    """O modelo com rosto só nas amostras em que o modelo sem rosto tem confiança abaixo de τ."""
    duvida = p_maos.max(1) < tau
    return np.where(duvida[:, None], p_rosto, p_maos)


def probas(config: str, p: dict[str, np.ndarray]) -> np.ndarray:
    """`p`: {"maos": ..., "rosto": ..., "estreito": ...} → as probabilidades da configuração."""
    if config in ("maos", "estreito"):
        return p[config]
    nome, valor = config.split("-", 1)
    return (fundir if nome == "fusao" else portao)(p["maos"], p["rosto"], float(valor))


# --- LOSO ------------------------------------------------------------------------------------------------


def juntar(d: rosto_v2.Dados) -> Conjunto:
    todos = Conjunto(n_atributos=d.conjs["treino"].n_atributos)
    for g in ("treino", "validacao"):
        c = d.conjs[g]
        for i in range(len(c)):
            todos.add(c.x[i], c.y[i], c.sinalizador[i], c.origem[i], c.parada[i], c.moldes[i], c.video[i])
    return todos


def validacao_interna(pessoas: list[str], fora: str) -> list[str]:
    """A próxima pessoa do MINDS e a próxima do IFCE depois de `fora`, em ordem alfabética circular."""
    ordem = sorted(pessoas)
    i = ordem.index(fora)
    rodada = ordem[i + 1 :] + ordem[:i]
    out = []
    for base in ("minds-", "ifce-"):
        out += [p for p in rodada if p.startswith(base)][:1]
    return out


def treinar_tipo(tipo: str, x, y, s, parada, moldes, idx_tr, idx_va, n, lambda_max, pasta: Path, log):
    if tipo == "maos":
        x = x[:, :, :N_ATRIBUTOS]
    x_tr, y_tr = com_aumento(x[idx_tr], y[idx_tr], [parada[i] for i in idx_tr], moldes, SEMENTE_LOSO)
    pessoas, _ = rosto_v2.ids([s[i] for i in idx_tr])
    kw: dict = {}
    if tipo != "maos":
        v = rosto_v2.VARIANTES[3 if tipo == "rosto" else 5]
        kw = dict(rosto_inicio=N_ATRIBUTOS, p_moddrop=v.p_moddrop, sinalizadores=np.concatenate([pessoas, pessoas]),
                  lambda_max=lambda_max, rosto_estreito=v.rosto_estreito, ruido_rosto=v.ruido_rosto)
    modelo = treinar_gru(x_tr, y_tr, x[idx_va], y[idx_va], n, seed=SEMENTE_LOSO, checkpoint=pasta / f"checkpoint-{tipo}",
                         retomar=True, log=log, **kw)
    return modelo, x


def dobra(base: Path, d: rosto_v2.Dados, todos: Conjunto, fora: str, lambda_max: float, log=print) -> None:
    """Treina os três modelos sem `fora` e grava as probabilidades da validação interna e de `fora`."""
    pasta = raiz(base) / "loso" / fora
    pessoas = sorted(set(todos.sinalizador))
    val = validacao_interna(pessoas, fora)
    s = np.array(todos.sinalizador)
    idx_out = np.flatnonzero(s == fora)
    idx_va = np.flatnonzero(np.isin(s, val))
    idx_tr = np.flatnonzero(~np.isin(s, val + [fora]))
    x, y = todos.matriz(), indices(todos, d.classes)
    moldes = [m for i in idx_tr for m in todos.moldes[i]]
    for tipo in TIPOS:
        destino = pasta / f"{tipo}.npz"
        if destino.exists():
            continue
        t = time.time()
        modelo, xx = treinar_tipo(tipo, x, y, todos.sinalizador, todos.parada, moldes, idx_tr, idx_va, len(d.classes),
                                  lambda_max, pasta, log)
        pasta.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_suffix(".tmp.npz")
        np.savez(tmp, va=prever_proba(modelo, xx[idx_va]), fora=prever_proba(modelo, xx[idx_out]),
                 y_va=y[idx_va], y_fora=y[idx_out], val=np.array(val))
        tmp.replace(destino)
        log(f"{fora} {tipo}: {(time.time() - t) / 60:.1f} min")


def avaliar_loso(base: Path, classes: list[str]) -> dict:
    """Acurácia só nos sinais da pessoa de fora, por configuração (limite escolhido na validação interna)."""
    idx_nenhum, n = classes.index(NENHUM), len(classes)
    pastas = sorted(p for p in (raiz(base) / "loso").iterdir() if all((p / f"{t}.npz").exists() for t in TIPOS))
    por_config: dict[str, dict[str, float]] = {c: {} for c in configs()}
    for pasta in pastas:
        z = {t: np.load(pasta / f"{t}.npz") for t in TIPOS}
        y_va, y_out = z["maos"]["y_va"], z["maos"]["y_fora"]
        sinais = y_out != idx_nenhum
        for c in configs():
            p_va = probas(c, {t: z[t]["va"] for t in TIPOS})
            p_out = probas(c, {t: z[t]["fora"] for t in TIPOS})
            lim = escolher_limite(p_va, y_va, idx_nenhum, n)
            pred = aplicar_limite(p_out, lim, idx_nenhum)
            por_config[c][pasta.name] = float((pred[sinais] == y_out[sinais]).mean()) if sinais.any() else float("nan")
    return por_config


def escolher(base: Path, classes: list[str], log=print) -> dict:
    por = avaliar_loso(base, classes)
    medias = {c: float(np.nanmean(list(v.values()))) for c, v in por.items() if v}
    melhor = max(medias.values())
    escolhida = next(c for c in configs() if c in medias and melhor - medias[c] < EMPATE)
    out = {"escolhida": escolhida, "medias": medias, "por_pessoa": por, "pessoas": len(next(iter(por.values())))}
    (raiz(base) / "escolha.json").write_text(json.dumps(_limpar(out), indent=1) + "\n", encoding="utf-8")
    log(f"escolhida pela LOSO: {escolhida} ({pct(medias[escolhida])}); sem rosto: {pct(medias['maos'])}")
    return out


# --- Teste final ---------------------------------------------------------------------------------------


def metricas_combinadas(d: rosto_v2.Dados, config: str, seed: int, base: Path) -> dict:
    """B1/B2 no teste: combina os modelos das variantes 1 e 3 do rosto v2 (mesma semente e divisão)."""
    m1, meta1 = carregar_pesos(rosto_v2.raiz(base) / rosto_v2.VARIANTES[1].nome / f"semente-{seed}")
    m3, _ = carregar_pesos(rosto_v2.raiz(base) / rosto_v2.VARIANTES[3].nome / f"semente-{seed}")
    v3 = json.loads((rosto_v2.raiz(base) / rosto_v2.VARIANTES[3].nome / f"semente-{seed}" / "metricas.json").read_text(encoding="utf-8"))
    classes, n = d.classes, len(d.classes)
    if meta1["classes"] != classes:
        raise ValueError("classes diferentes entre os modelos e os dados")
    idx_nenhum = classes.index(NENHUM)

    def p(conj: Conjunto) -> np.ndarray:
        x = conj.matriz()
        return probas(config, {"maos": prever_proba(m1, x[:, :, :N_ATRIBUTOS]), "rosto": prever_proba(m3, x)})

    tr, va, te, ext = (d.conjs[g] for g in ("treino", "validacao", "teste", "externo"))
    y_tr, y_va, y_te = indices(tr, classes), indices(va, classes), indices(te, classes)
    p_va, p_te = p(va), p(te)
    lim = escolher_limite(p_va, y_va, idx_nenhum, n)
    pred, pred_va = aplicar_limite(p_te, lim, idx_nenhum), aplicar_limite(p_va, lim, idx_nenhum)
    sinais = y_te != idx_nenhum
    pessoa_te, origem_te = np.array(te.sinalizador), np.array(te.origem)
    mask_v3 = sinais & np.isin(pessoa_te, TESTE_V3) & np.isin(origem_te, ["minds", "ifce"])
    crit = criterio(y_te, pred, classes, sinais_por_base(tr, classes), mask_v3)
    por_pessoa = {q: float((pred[mask_v3 & (pessoa_te == q)] == y_te[mask_v3 & (pessoa_te == q)]).mean()) for q in TESTE_V3}
    s_va, pessoa_va = y_va != idx_nenhum, np.array(va.sinalizador)
    for q in rosto_v2.VALIDACAO_V3:
        m = s_va & (pessoa_va == q)
        por_pessoa[q] = float((pred_va[m] == y_va[m]).mean())
    s_tr = y_tr != idx_nenhum
    acc_tr = float((p(tr)[s_tr].argmax(1) == y_tr[s_tr]).mean())
    acc_va = float((p_va[s_va].argmax(1) == y_va[s_va]).mean())
    synae = []
    if len(ext):
        y_ext = indices(ext, classes)
        p_ext = aplicar_limite(p(ext), lim, idx_nenhum)
        synae = [{"video": ext.video[i], "real": ext.y[i], "previsto": classes[p_ext[i]], "acertou": bool(p_ext[i] == y_ext[i])}
                 for i in range(len(ext))]
    return {
        "variante": config, "seed": seed, "limite": lim, "criterio": crit, "por_pessoa": por_pessoa,
        "treino_vs_validacao": {"treino": acc_tr, "validacao": acc_va},
        # O rosto entra pelo modelo da variante 3: o vazamento dele é o da combinação (conservador).
        "vazamento_representacao": v3["vazamento_representacao"], "synae": synae,
        "combinacao": {"maos": rosto_v2.VARIANTES[1].nome, "rosto": rosto_v2.VARIANTES[3].nome},
    }


def final(base: Path, d: rosto_v2.Dados, log=print) -> str:
    escolha = json.loads((raiz(base) / "escolha.json").read_text(encoding="utf-8"))
    c = escolha["escolhida"]
    ref = rosto_v2.resumo_variante(rosto_v2.ler_variante(base, rosto_v2.VARIANTES[1]))
    if c == "maos":
        r, nome = None, "maos"
    elif c == "estreito":
        runs = rosto_v2.ler_variante(base, rosto_v2.VARIANTES[5])
        if len(runs) < 5:
            raise RuntimeError("rode antes: python -m treino.rosto_v2 rodar --variante 5")
        r, nome = rosto_v2.resumo_variante(runs), rosto_v2.VARIANTES[5].nome
    else:
        runs = []
        for seed in range(5):
            pasta = raiz(base) / "final" / c / f"semente-{seed}"
            pasta.mkdir(parents=True, exist_ok=True)
            m = metricas_combinadas(d, c, seed, base)
            (pasta / "metricas.json").write_text(json.dumps(_limpar(m), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            runs.append(m)
        r, nome = rosto_v2.resumo_variante(runs), c
    partes = [
        "# Rosto v3, frente B: resultado (docs/machine-learning.md)\n",
        f"Escolha pela LOSO ({escolha['pessoas']} pessoas, semente 0, só sinais da pessoa de fora):\n",
        tabela(["configuração", "média por pessoa"], [[k, pct(v)] for k, v in escolha["medias"].items()]),
        f"\n**Escolhida: `{c}`.**\n",
    ]
    if r is None:
        partes.append("A LOSO escolheu o modelo sem rosto: nenhuma forma de juntar o rosto ajudou em gente nova.")
    else:
        itens = rosto_v2.avaliar(ref, r)
        ok = all(p for _, p in itens)
        partes += [
            "\n## Teste final (5 sementes, vídeos de teste do v3)\n",
            tabela(["modelo", "acurácia", "F1", "outra base", "pior pessoa", "treino−validação", "vazamento só rosto", "Synae"],
                   [[n_, pct(s["acuracia"]), pct(s["f1"]), pct(s["outra_base"]), pct(s["pior_pessoa"]),
                     f"{100 * s['diferenca_tv']:.1f}", pct(s["vazamento_so_rosto"]), f"{s['synae']} de {s['synae_total']}"]
                    for n_, s in (("1-sem-rosto", ref), (nome, r))]),
            f"\n**Critério (seção 5 do rosto v2): {'passou' if ok else 'não passou'}** — "
            + "; ".join(f"{t}: {'sim' if p else 'não'}" for t, p in itens),
        ]
    texto = "\n".join(partes) + "\n"
    (raiz(base) / "relatorio.md").write_text(texto, encoding="utf-8")
    return texto


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.rosto_v3")
    parser.add_argument("acao", choices=["loso", "escolher", "final"])
    parser.add_argument("--pessoas", nargs="*", help="só estas dobras da LOSO (para dividir entre processos)")
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args(argv)
    torch.set_num_threads(args.threads)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = data_dir()
    log = lambda m: print(m, flush=True)  # noqa: E731
    d = rosto_v2.preparar(base, rosto=True, log=log)
    if args.acao == "loso":
        todos = juntar(d)
        lam = rosto_v2.ler_lambda(base)
        for fora in args.pessoas or sorted(set(todos.sinalizador)):
            dobra(base, d, todos, fora, lam, log)
    elif args.acao == "escolher":
        escolher(base, d.classes, log)
    else:
        print(final(base, d, log))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
