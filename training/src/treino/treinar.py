"""Treino: confere o manifesto, monta os conjuntos por sinalizador, treina RF e GRU e escreve o relatório.

Uso: python -m treino.treinar [--sem-loso] [--seed N]
Saída em SINALUME_DATA_DIR/execucoes/<data-hora>/: relatorio.md, modelo.safetensors, modelo.json e
modelo.sha256.
"""

import argparse
import collections
import sys
from datetime import datetime

import numpy as np

from treino import manifesto
from treino.config import data_dir
from treino.dados import Conjunto, carregar, carregar_divisao
from treino.landmarks import VERSAO_EXTRATOR, modelos
from treino.modelos import (
    acuracia_balanceada,
    aplicar_limite,
    atributos_rf,
    classes_de,
    escolher_limite,
    prever_proba,
    salvar_pesos,
    treinar_gru,
    treinar_rf,
)
from treino.normalizar import N_ATRIBUTOS, N_QUADROS, VERSAO_NORMALIZACAO
from treino.rotulos import NENHUM

ATRIBUICAO = (
    "MINDS-Libras (Almeida et al., Zenodo 2667329, CC BY 4.0) e dataset-libras do IFCE Aracati "
    "(Sousa Castro et al., github.com/jmsousa07/dataset-libras, CC BY 4.0). Landmarks extraídos por nós."
)


def indices(conj: Conjunto, classes: list[str]) -> np.ndarray:
    pos = {c: i for i, c in enumerate(classes)}
    return np.array([pos[c] for c in conj.y], dtype=np.int64)


def pct(v: float) -> str:
    return f"{100 * v:.1f}%"


def tabela(cab: list[str], linhas: list[list]) -> str:
    out = ["| " + " | ".join(cab) + " |", "|" + "---|" * len(cab)]
    out += ["| " + " | ".join(str(c) for c in linha) + " |" for linha in linhas]
    return "\n".join(out)


def falsos_positivos(y, pred_bruto, pred_lim, origem, idx_nenhum, classes) -> str:
    mask = y == idx_nenhum
    if not mask.any():
        return "Sem amostras de \"nenhum sinal\" no teste.\n"
    linhas = []
    for o in sorted(set(np.asarray(origem)[mask])):
        m = mask & (np.asarray(origem) == o)
        linhas.append([o, int(m.sum()), pct((pred_bruto[m] != idx_nenhum).mean()), pct((pred_lim[m] != idx_nenhum).mean())])
    texto = tabela(["origem", "amostras", "falso positivo sem limite", "com limite"], linhas)
    erros = collections.Counter(classes[p] for p in pred_lim[mask] if p != idx_nenhum)
    if erros:
        texto += "\n\nSinais que mais aparecem como falso positivo (com limite): " + ", ".join(
            f"{s} ({n})" for s, n in erros.most_common(8)
        )
    return texto + "\n"


def matriz_confusao(y, pred, classes) -> str:
    presentes = [i for i in range(len(classes)) if (y == i).any() or (pred == i).any()]
    curto = {i: classes[i][:6] for i in presentes}
    linhas = []
    for i in presentes:
        if not (y == i).any():
            continue
        linhas.append([f"**{classes[i]}**"] + [int(((y == i) & (pred == j)).sum()) or "" for j in presentes])
    return tabela(["real \\ previsto"] + [curto[j] for j in presentes], linhas)


def loso_rf(conjs: dict[str, Conjunto], classes: list[str], seed: int, log=print) -> str:
    """Validação cruzada deixando um sinalizador de fora, só com os datasets (sem webcam)."""
    todos = Conjunto()
    for g in ("treino", "validacao", "teste"):
        c = conjs[g]
        for x, y, s, o in zip(c.x, c.y, c.sinalizador, c.origem, strict=True):
            if o != "webcam":
                todos.add(x, y, s, o)
    x, y = todos.matriz(), indices(todos, classes)
    grupos = np.array(todos.sinalizador)
    feats = atributos_rf(x)
    linhas, accs = [], []
    for s in sorted(set(grupos)):
        teste = grupos == s
        rf = treinar_rf(x[~teste], y[~teste], seed)
        acc = float((rf.predict(feats[teste]) == y[teste]).mean())
        accs.append(acc)
        linhas.append([s, int(teste.sum()), pct(acc)])
        log(f"  LOSO {s}: {pct(acc)}")
    return (
        tabela(["sinalizador fora do treino", "amostras", "acurácia RF"], linhas)
        + f"\n\nMédia {pct(np.mean(accs))}, desvio {pct(np.std(accs))}, pior {pct(np.min(accs))}.\n"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.treinar")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--sem-loso", action="store_true", help="pula a validação cruzada do RF")
    args = parser.parse_args(argv)

    base = data_dir()
    listed = manifesto.conferir(base)  # para aqui se algum arquivo divergir
    divisao = carregar_divisao()
    conjs = carregar(base, list(listed), divisao)
    tr, va, te, wc = (conjs[g] for g in ("treino", "validacao", "teste", "webcam_sinais"))
    classes = classes_de(tr.y)
    idx_nenhum = classes.index(NENHUM)
    for nome, c in (("validação", va), ("teste", te), ("webcam", wc)):
        fora = set(c.y) - set(classes)
        if fora:
            raise ValueError(f"sinais em {nome} que não estão no treino: {sorted(fora)}")
    n = len(classes)
    y_tr, y_va, y_te = indices(tr, classes), indices(va, classes), indices(te, classes)
    x_tr, x_va, x_te = tr.matriz(), va.matriz(), te.matriz()
    print(f"treino {len(tr)}, validação {len(va)}, teste {len(te)}, webcam {len(wc)}; {n} classes")

    print("Random Forest...")
    rf = treinar_rf(x_tr, y_tr, args.seed)
    proba_rf_va = rf.predict_proba(atributos_rf(x_va))
    lim_rf = escolher_limite(proba_rf_va, y_va, idx_nenhum, n)
    proba_rf_te = rf.predict_proba(atributos_rf(x_te))

    print("GRU...")
    gru = treinar_gru(x_tr, y_tr, x_va, y_va, n, seed=args.seed)
    lim = escolher_limite(prever_proba(gru, x_va), y_va, idx_nenhum, n)
    proba_te = prever_proba(gru, x_te)
    pred_bruto, pred = proba_te.argmax(1), aplicar_limite(proba_te, lim, idx_nenhum)
    pred_rf_bruto, pred_rf = proba_rf_te.argmax(1), aplicar_limite(proba_rf_te, lim_rf, idx_nenhum)

    sinais = y_te != idx_nenhum
    origem_te = np.array(te.origem)

    def acc(p, m):
        return pct((p[m] == y_te[m]).mean()) if m.any() else "-"

    linhas_cmp = []
    for nome, pb, pl, l in (("Random Forest", pred_rf_bruto, pred_rf, lim_rf), ("GRU", pred_bruto, pred, lim)):
        linhas_cmp.append(
            [nome, l, acc(pb, sinais), acc(pl, sinais), acc(pl, sinais & (origem_te == "minds")),
             acc(pl, sinais & (origem_te == "ifce")), pct(acuracia_balanceada(y_te, pl, n))]
        )

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    saida = base / "execucoes" / stamp
    metadados = {
        "classes": classes,
        "nenhum": NENHUM,
        "limite_confianca": lim,
        "n_quadros": N_QUADROS,
        "n_atributos": N_ATRIBUTOS,
        "versao_extrator": VERSAO_EXTRATOR,
        "versao_normalizacao": VERSAO_NORMALIZACAO,
        "modelos_mediapipe": {m.nome: m.sha256 for m in modelos().values()},
        "manifesto_sha256": manifesto.resumo(listed),
        "divisao": {g: divisao[g] for g in ("treino", "validacao", "teste")},
        "seed": args.seed,
        "atribuicao": ATRIBUICAO,
    }
    hashes = salvar_pesos(gru, saida, metadados)

    por_sinal = []
    for i, c in enumerate(classes):
        m = y_te == i
        if m.any():
            por_sinal.append([c, int(m.sum()), pct((pred[m] == i).mean()), pct((pred_rf[m] == i).mean())])
    por_pessoa = []
    for s in sorted(set(te.sinalizador)):
        m = (np.array(te.sinalizador) == s) & sinais
        por_pessoa.append([s, int(m.sum()), acc(pred, m)])

    contagem = collections.Counter((g, o) for g, c in conjs.items() for o in c.origem)
    partes = [
        f"# Relatório de treino {stamp}\n",
        f"{ATRIBUICAO}\n",
        f"- Manifesto: {len(listed)} arquivos, SHA-256 `{manifesto.resumo(listed)}`",
        f"- Extrator v{VERSAO_EXTRATOR}, normalização v{VERSAO_NORMALIZACAO}, {N_QUADROS} quadros × {N_ATRIBUTOS} atributos",
        f"- Divisão por sinalizador (`training/divisao.json`): teste = {', '.join(divisao['teste'])}",
        f"- Pesos: `modelo.safetensors` `{hashes['modelo.safetensors'][:16]}…`\n",
        "## Amostras\n",
        tabela(["grupo", "origem", "amostras"], [[g, o, n_] for (g, o), n_ in sorted(contagem.items())]),
        "\n## Comparação no teste (sinalizadores que não aparecem no treino)\n",
        "Acurácia só nas amostras de sinais; a acurácia balanceada inclui \"nenhum sinal\". O limite de "
        "confiança foi escolhido na validação.\n",
        tabela(["modelo", "limite", "sinais (sem limite)", "sinais (com limite)", "MINDS", "IFCE", "balanceada"], linhas_cmp),
        "\n## Falsos positivos (\"nenhum sinal\" que virou sinal), GRU\n",
        falsos_positivos(y_te, pred_bruto, pred, te.origem, idx_nenhum, classes),
        "\n## Acurácia por sinal no teste (com limite)\n",
        tabela(["sinal", "amostras", "GRU", "RF"], por_sinal),
        "\n## Acurácia por sinalizador do teste (GRU, com limite)\n",
        tabela(["sinalizador", "amostras", "acurácia"], por_pessoa),
        "\n## Matriz de confusão (GRU, teste, com limite)\n",
        matriz_confusao(y_te, pred, classes),
    ]
    if len(wc):
        y_wc = indices(wc, classes)
        p_wc = aplicar_limite(prever_proba(gru, wc.matriz()), lim, idx_nenhum)
        linhas = [[c, int((y_wc == i).sum()), pct((p_wc[y_wc == i] == i).mean())] for i, c in enumerate(classes) if (y_wc == i).any()]
        partes += [
            "\n## Webcam própria (câmera comum, nunca usada no treino)\n",
            f"Acurácia geral: {pct((p_wc == y_wc).mean())} (no teste dos datasets: {acc(pred, sinais)}).\n",
            tabela(["sinal", "gravações", "acurácia"], linhas),
            "\n" + matriz_confusao(y_wc, p_wc, classes),
        ]
    if not args.sem_loso:
        print("Validação cruzada do RF (um sinalizador fora por vez)...")
        partes += ["\n## Random Forest, deixando um sinalizador de fora\n", loso_rf(conjs, classes, args.seed)]

    (saida / "relatorio.md").write_text("\n".join(partes) + "\n", encoding="utf-8")
    print(f"relatório e pesos em {saida}")
    print("\n".join(" | ".join(map(str, linha)) for linha in linhas_cmp))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
