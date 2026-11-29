"""Treino: confere o manifesto, monta os conjuntos por sinalizador, treina RF e GRU e escreve o relatório.

Uso: python -m treino.treinar [--perfil gratuito|cc-by] [--rosto] [--seed N] [--sem-loso] [--retomar PASTA]
- `--perfil`: as fontes do treino pela licença (treino.fontes.PERFIS). `gratuito` é o modelo principal.
- `--rosto`: acrescenta os 52 blendshapes e o indicador de rosto a cada quadro (154 atributos).
- `--retomar`: continua a GRU do checkpoint de uma execução interrompida (a pasta dela).
Saída em SINALUME_DATA_DIR/execucoes/<data-hora>/: relatorio.md, metricas.json, modelo.safetensors,
modelo.json, modelo.sha256 e checkpoint/ (da GRU, em safetensors e JSON).
"""

import argparse
import collections
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from treino import manifesto
from treino.aumento import ALTURA_APOIO, com_aumento
from treino.config import data_dir, landmarks_dir
from treino.dados import Conjunto, carregar, carregar_divisao, ler_npz
from treino.fontes import AVISO_NC, PERFIS, licencas, nao_comercial
from treino.landmarks import RECORTE_ROSTO, VERSAO_EXTRATOR, modelos
from treino.metricas import TESTE_V3, confianca, criterio, erros_outra_base, f1_macro, fracao, por_classe, rejeicao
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
from treino.normalizar import LIMITE_VELOCIDADE, N_QUADROS, VERSAO_NORMALIZACAO, analisar
from treino.rotulos import NENHUM


def atribuicao(perfil: str) -> str:
    partes = [f"{d['nome']} ({d['registro']}, {d['licenca']})" for d in licencas(perfil)]
    texto = "Dados de treino: " + "; ".join(partes) + ". Landmarks extraídos por nós."
    return texto + (f" {AVISO_NC}" if nao_comercial(perfil) else "")


def indices(conj: Conjunto, classes: list[str]) -> np.ndarray:
    pos = {c: i for i, c in enumerate(classes)}
    return np.array([pos[c] for c in conj.y], dtype=np.int64)


def pct(v: float) -> str:
    return "-" if v != v else f"{100 * v:.1f}%"  # NaN vira "-"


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


def confusoes(y, pred, classes, n=15) -> str:
    """As confusões mais frequentes (real → previsto), para quando a matriz é grande demais para ler."""
    c = collections.Counter((int(r), int(p)) for r, p in zip(y, pred, strict=True) if r != p)
    if not c:
        return "Nenhuma confusão.\n"
    return tabela(["real", "previsto", "vezes"], [[classes[r], classes[p], k] for (r, p), k in c.most_common(n)])


@dataclass
class PorPessoa:
    """Validação deixando um sinalizador de fora (RF), nas duas versões da acurácia."""

    linhas: list[list] = field(default_factory=list)
    pessoas: list[str] = field(default_factory=list)
    so_sinais: list[float] = field(default_factory=list)
    com_nenhum: list[float] = field(default_factory=list)
    erros_outra_base: int = 0
    erros_entre_sinais: int = 0

    @property
    def fracao_outra_base(self) -> float:
        return self.erros_outra_base / max(self.erros_entre_sinais, 1)


def sem_webcam(conjs: dict[str, Conjunto]) -> Conjunto:
    todos = Conjunto(n_atributos=conjs["treino"].n_atributos)
    for g in ("treino", "validacao", "teste"):
        c = conjs[g]
        for i, o in enumerate(c.origem):
            if o != "webcam":
                todos.add(c.x[i], c.y[i], c.sinalizador[i], o, c.parada[i], c.moldes[i], c.video[i])
    return todos


def validacao_por_pessoa(
    todos: Conjunto, classes: list[str], seed: int, aumentar: bool = True, log=print
) -> PorPessoa:
    """Cada sinalizador fica fora do treino uma vez. Com `aumentar`, o treino de cada rodada ganha o
    aumento da mão parada, com moldes só dos exemplos de treino daquela rodada."""
    x, y = todos.matriz(), indices(todos, classes)
    idx_nenhum = classes.index(NENHUM)
    grupos = np.array(todos.sinalizador)
    feats = atributos_rf(x)
    base_de = sinais_por_base(todos, classes)
    r = PorPessoa()
    for s in sorted(set(grupos)):
        teste = grupos == s
        treino = np.flatnonzero(~teste)
        x_tr, y_tr = x[treino], y[treino]
        if aumentar:
            moldes = [m for i in treino for m in todos.moldes[i]]
            x_tr, y_tr = com_aumento(x_tr, y_tr, [todos.parada[i] for i in treino], moldes, seed)
        rf = treinar_rf(x_tr, y_tr, seed)
        pred, real = rf.predict(feats[teste]), y[teste]
        sinais = real != idx_nenhum
        acc_s = float((pred[sinais] == real[sinais]).mean()) if sinais.any() else float("nan")
        acc_t = float((pred == real).mean())
        outra, entre = contar_outra_base(real, pred, base_de)
        r.pessoas.append(str(s))
        r.so_sinais.append(acc_s)
        r.com_nenhum.append(acc_t)
        r.erros_outra_base += outra
        r.erros_entre_sinais += entre
        r.linhas.append(
            [s, int(sinais.sum()), int(teste.sum()), pct(acc_s), pct(acc_t), outra_base(real, pred, base_de)]
        )
        log(f"  {s}: só sinais {pct(acc_s)}, com nenhum sinal {pct(acc_t)}")
    return r


def resumo(valores: list[float]) -> str:
    v = np.array([a for a in valores if not np.isnan(a)])
    return f"média {pct(v.mean())}, desvio {pct(v.std())}, pior {pct(v.min())}"


def texto_por_pessoa(r: PorPessoa) -> str:
    cab = [
        "sinalizador fora do treino",
        "amostras de sinais",
        "amostras com nenhum sinal",
        "só sinais",
        "com nenhum sinal",
        "erros em sinais de outra base",
    ]
    texto = (
        tabela(cab, r.linhas)
        + f"\n\n- Só sinais: {resumo(r.so_sinais)}.\n"
        + f"- Com \"nenhum sinal\": {resumo(r.com_nenhum)}.\n"
        + f"- Erros em sinais de outra base, somados: {pct(r.fracao_outra_base)} "
        f"({r.erros_outra_base} de {r.erros_entre_sinais}). É a fração dos erros entre sinais que caem num "
        "sinal que só existe em outra base (MINDS, IFCE ou EQT): alta, o modelo está reconhecendo o jeito do "
        "vídeo, e não o sinal.\n"
    )
    eqt = [v for p, v in zip(r.pessoas, r.so_sinais, strict=True) if p.startswith("eqt-")]
    if eqt:
        texto += f"- Só as 5 pessoas do EQT (LOSO do EQT, fora do critério): {resumo(eqt)}.\n"
    return texto


def sinais_por_base(conj: Conjunto, classes: list[str]) -> dict[int, str]:
    """Índice da classe → base de origem do sinal ("nenhum sinal" fica de fora)."""
    pos = {c: i for i, c in enumerate(classes)}
    return {pos[s]: o for s, o in zip(conj.y, conj.origem, strict=True) if s != NENHUM}


def contar_outra_base(y: np.ndarray, pred: np.ndarray, base_de: dict[int, str]) -> tuple[int, int]:
    """(erros em que o previsto é de outra base que o real, erros entre sinais)."""
    return erros_outra_base(y, pred, base_de)


def outra_base(y: np.ndarray, pred: np.ndarray, base_de: dict[int, str]) -> str:
    """Fração dos erros entre sinais em que o previsto é de outra base que o real."""
    outra, entre = contar_outra_base(y, pred, base_de)
    return pct(outra / entre) if entre else "-"


def secao_repouso_webcam(base, arquivos: list[str], te: Conjunto, pred: np.ndarray, idx_nenhum: int) -> list[str]:
    """Velocidade das mãos paradas nas gravações de "nenhum sinal" da webcam, ao lado do limite da
    normalização, e os falsos positivos da sessão de "nenhum sinal" do teste."""
    vels = []
    for rel in arquivos:
        pontos, tempo, w, h, meta = ler_npz(landmarks_dir(base) / rel)
        if meta["sinal"] != NENHUM:
            continue
        a = analisar(pontos, w, h, tempo)
        for i in (0, 1):
            baixa = ~np.isnan(a.altura[:, i]) & (a.altura[:, i] > ALTURA_APOIO)
            v = a.vel[baixa, i]
            vels.append(v[~np.isnan(v)])
    v = np.concatenate(vels) if vels else np.array([])
    out = ['\n## Webcam: mãos paradas e "nenhum sinal"\n']
    if len(v):
        p50, p95 = np.percentile(v, [50, 95])
        out.append(
            f"Velocidade do pulso das mãos baixas (mais de {ALTURA_APOIO} largura de ombro abaixo dos "
            f'ombros) nas gravações de "nenhum sinal": mediana {p50:.2f}, p95 {p95:.2f} larguras de '
            f"ombro/s; {pct(float((v < LIMITE_VELOCIDADE).mean()))} dos quadros abaixo do "
            f"LIMITE_VELOCIDADE ({LIMITE_VELOCIDADE}).\n"
        )
    else:
        out.append('Sem mãos baixas nas gravações de "nenhum sinal".\n')
    m = (np.array(te.origem) == "webcam") & (np.array(te.y) == NENHUM)
    if m.any():
        out.append(
            'Falsos positivos da sessão de "nenhum sinal" do teste (GRU, com limite): '
            f"{pct(float((pred[m] != idx_nenhum).mean()))} de {int(m.sum())} gravações.\n"
        )
    else:
        out.append('Sem sessão de "nenhum sinal" da webcam no teste.\n')
    return out


# --- Dados e execução ---------------------------------------------------------------------------------


@dataclass
class Dados:
    conjs: dict[str, Conjunto]
    classes: list[str]
    listed: dict[str, str]
    divisao: dict
    perfil: str
    rosto: bool
    excluir: bool
    base: Path


def preparar(base: Path, perfil: str, rosto: bool, excluir: bool = True, log=print) -> Dados:
    listed = manifesto.conferir(base)  # para aqui se algum arquivo divergir
    divisao = carregar_divisao()
    conjs = carregar(base, list(listed), divisao, rosto=rosto, fontes=set(PERFIS[perfil]), excluir=excluir)
    classes = classes_de(conjs["treino"].y)
    for nome in ("validacao", "teste", "webcam_sinais", "externo"):
        fora = set(conjs[nome].y) - set(classes)
        if fora:
            raise ValueError(f"sinais em {nome} que não estão no treino: {sorted(fora)}")
    log(
        f"perfil {perfil}{' com rosto' if rosto else ''}: treino {len(conjs['treino'])}, validação "
        f"{len(conjs['validacao'])}, teste {len(conjs['teste'])}, externo {len(conjs['externo'])}; {len(classes)} classes"
    )
    return Dados(conjs, classes, listed, divisao, perfil, rosto, excluir, base)


def _f(v):
    """float para o JSON (NaN vira null)."""
    return None if v is None or v != v else float(v)


def executar(
    d: Dados, seed: int, saida: Path, loso: bool = True, retomar: bool = False, log=print
) -> dict:
    """Treina RF e GRU com a semente dada e grava em `saida` o relatório, as métricas e os pesos."""
    inicio = time.time()
    conjs, classes = d.conjs, d.classes
    tr, va, te, wc, ext = (conjs[g] for g in ("treino", "validacao", "teste", "webcam_sinais", "externo"))
    idx_nenhum = classes.index(NENHUM)
    n = len(classes)
    y_tr, y_va, y_te = indices(tr, classes), indices(va, classes), indices(te, classes)
    x_tr, x_va, x_te = tr.matriz(), va.matriz(), te.matriz()

    x_tr_a, y_tr_a = com_aumento(x_tr, y_tr, tr.parada, tr.todos_os_moldes(), seed)
    log(f"aumento da mão parada: treino de {len(x_tr)} para {len(x_tr_a)} exemplos")

    log("Random Forest...")
    rf = treinar_rf(x_tr_a, y_tr_a, seed)
    proba_rf_va = rf.predict_proba(atributos_rf(x_va))
    lim_rf = escolher_limite(proba_rf_va, y_va, idx_nenhum, n)
    proba_rf_te = rf.predict_proba(atributos_rf(x_te))

    log("GRU...")
    gru = treinar_gru(x_tr_a, y_tr_a, x_va, y_va, n, seed=seed, checkpoint=saida / "checkpoint", retomar=retomar, log=log)
    lim = escolher_limite(prever_proba(gru, x_va), y_va, idx_nenhum, n)
    proba_te = prever_proba(gru, x_te)
    pred_bruto, pred = proba_te.argmax(1), aplicar_limite(proba_te, lim, idx_nenhum)
    pred_rf_bruto, pred_rf = proba_rf_te.argmax(1), aplicar_limite(proba_rf_te, lim_rf, idx_nenhum)

    sinais = y_te != idx_nenhum
    origem_te = np.array(te.origem)
    pessoa_te = np.array(te.sinalizador)
    base_de = sinais_por_base(tr, classes)
    mask_v3 = sinais & np.isin(pessoa_te, TESTE_V3) & np.isin(origem_te, ["minds", "ifce"])

    def acc(p, m):
        return float((p[m] == y_te[m]).mean()) if m.any() else float("nan")

    bases = [b for b in ("minds", "ifce", "eqt") if b in PERFIS[d.perfil]]
    linhas_cmp = []
    for nome, pb, pl, limite in (("Random Forest", pred_rf_bruto, pred_rf, lim_rf), ("GRU", pred_bruto, pred, lim)):
        linhas_cmp.append(
            [nome, limite, pct(acc(pb, sinais)), pct(acc(pl, sinais))]
            + [pct(acc(pl, sinais & (origem_te == b))) for b in bases]
            + [pct(acuracia_balanceada(y_te, pl, n))]
        )

    crit = {
        "gru": criterio(y_te, pred, classes, base_de, mask_v3),
        "rf": criterio(y_te, pred_rf, classes, base_de, mask_v3),
    }
    presentes = sorted(set(y_te[sinais].tolist()))
    classes_gru = por_classe(y_te[sinais], pred[sinais], classes, presentes)
    conf_acerto, conf_erro = confianca(proba_te[sinais], y_te[sinais], pred[sinais])

    # Treino x validação (atalho por pessoa: se o rosto aumentar essa diferença, o modelo pode estar
    # reconhecendo a pessoa, e não o sinal).
    s_tr, s_va = y_tr != idx_nenhum, y_va != idx_nenhum
    acc_tr = float((prever_proba(gru, x_tr[s_tr]).argmax(1) == y_tr[s_tr]).mean())
    acc_va = float((prever_proba(gru, x_va[s_va]).argmax(1) == y_va[s_va]).mean())

    # EQT: erros na base errada, nos dois sentidos.
    eqt = None
    if "eqt" in bases:
        m_eqt = sinais & (origem_te == "eqt")
        m_outras = sinais & np.isin(origem_te, ["minds", "ifce"])
        o1, e1 = erros_outra_base(y_te[m_eqt], pred[m_eqt], base_de)
        o2, e2 = erros_outra_base(y_te[m_outras], pred[m_outras], base_de)
        para_eqt = sum(
            1 for r, p in zip(y_te[m_outras], pred[m_outras], strict=True) if r != p and base_de.get(int(p)) == "eqt"
        )
        eqt = {
            "acuracia": acc(pred, m_eqt),
            "amostras": int(m_eqt.sum()),
            "f1_macro": f1_macro(y_te[m_eqt], pred[m_eqt], classes, sorted(set(y_te[m_eqt].tolist()))),
            "erros_eqt_em_outra_base": o1,
            "erros_eqt_entre_sinais": e1,
            "fracao_eqt_em_outra_base": fracao(o1, e1),
            "erros_minds_ifce_em_outra_base": o2,
            "erros_minds_ifce_virando_eqt": para_eqt,
            "erros_minds_ifce_entre_sinais": e2,
            "fracao_minds_ifce_virando_eqt": fracao(para_eqt, e2),
            "por_sinal": {
                classes[i]: acc(pred, m_eqt & (y_te == i)) for i in sorted(set(y_te[m_eqt].tolist()))
            },
            "por_pessoa": {p: acc(pred, m_eqt & (pessoa_te == p)) for p in sorted(set(pessoa_te[m_eqt]))},
        }

    # Teste externo (Synae), vídeo a vídeo.
    synae = []
    if len(ext):
        y_ext = indices(ext, classes)
        p_ext = prever_proba(gru, ext.matriz())
        pr_ext = aplicar_limite(p_ext, lim, idx_nenhum)
        for i in range(len(ext)):
            synae.append(
                {"video": ext.video[i], "pessoa": ext.sinalizador[i], "real": ext.y[i], "previsto": classes[pr_ext[i]],
                 "confianca": float(p_ext[i].max()), "acertou": bool(pr_ext[i] == y_ext[i])}
            )

    stamp = saida.name
    metadados = {
        "classes": classes,
        "nenhum": NENHUM,
        "limite_confianca": lim,
        "n_quadros": N_QUADROS,
        "n_atributos": int(x_tr.shape[2]),
        "rosto": d.rosto,
        "recorte_rosto": RECORTE_ROSTO if d.rosto else None,
        "versao_extrator": VERSAO_EXTRATOR,
        "versao_normalizacao": VERSAO_NORMALIZACAO,
        "modelos_mediapipe": {m.nome: m.sha256 for m in modelos().values()},
        "manifesto_sha256": manifesto.resumo(d.listed),
        "divisao": {g: d.divisao[g] for g in ("treino", "validacao", "teste")},
        "seed": seed,
        "perfil": d.perfil,
        "fontes": list(PERFIS[d.perfil]),
        "licencas": licencas(d.perfil),
        "aviso_nc": AVISO_NC if nao_comercial(d.perfil) else None,
        "atribuicao": atribuicao(d.perfil),
    }
    hashes = salvar_pesos(gru, saida, metadados)

    metricas = {
        "perfil": d.perfil,
        "rosto": d.rosto,
        "excluir": d.excluir,
        "seed": seed,
        "classes": n,
        "limite": {"gru": lim, "rf": lim_rf},
        "criterio": crit,
        "teste": {
            "gru_sinais": acc(pred, sinais),
            "rf_sinais": acc(pred_rf, sinais),
            "gru_balanceada": acuracia_balanceada(y_te, pred, n),
            "gru_f1_macro": float(np.mean([c.f1 for c in classes_gru])) if classes_gru else None,
            "gru_rejeicao_sinais": rejeicao(proba_te[sinais], lim),
            "gru_confianca_acertos": conf_acerto,
            "gru_confianca_erros": conf_erro,
            "gru_por_pessoa": {p: acc(pred, sinais & (pessoa_te == p)) for p in sorted(set(pessoa_te[sinais]))},
        },
        "treino_vs_validacao": {"treino": acc_tr, "validacao": acc_va},
        "eqt": eqt,
        "synae": synae,
        "loso": None,
    }

    por_sinal = [
        [c.nome, c.amostras, pct(c.precisao), pct(c.recall), pct(c.f1), pct(acc(pred_rf, sinais & (y_te == classes.index(c.nome))))]
        for c in classes_gru
    ]
    por_pessoa = [[p, int((sinais & (pessoa_te == p)).sum()), pct(v)] for p, v in metricas["teste"]["gru_por_pessoa"].items()]
    contagem = collections.Counter((g, o) for g, c in conjs.items() for o in c.origem)
    linhas_crit = [
        [m.upper() if m == "rf" else "GRU", c["amostras"], c["classes"], pct(c["acuracia"]), pct(c["outra_base"]),
         f"{c['erros_outra_base']} de {c['erros_entre_sinais']}", pct(c["f1_macro"])]
        for m, c in crit.items()
    ]
    partes = [
        f"# Relatório de treino {stamp}\n",
        f"{atribuicao(d.perfil)}\n",
        f"- Perfil `{d.perfil}`: fontes {', '.join(PERFIS[d.perfil])}"
        + (f". **{AVISO_NC}**" if nao_comercial(d.perfil) else ""),
        f"- Rosto: {'sim (52 blendshapes e indicador, recorte da cabeça)' if d.rosto else 'não'}; "
        f"{x_tr.shape[2]} atributos por quadro",
        f"- Manifesto: {len(d.listed)} arquivos, SHA-256 `{manifesto.resumo(d.listed)}`",
        f"- Extrator v{VERSAO_EXTRATOR}, normalização v{VERSAO_NORMALIZACAO}, {N_QUADROS} quadros",
        f"- Divisão por sinalizador (`training/divisao.json`): teste = {', '.join(d.divisao['teste'])}",
        f"- Semente {seed}; {n} classes",
        f"- Pesos: `modelo.safetensors` `{hashes['modelo.safetensors'][:16]}…`\n",
        "## Amostras\n",
        tabela(["grupo", "origem", "amostras"], [[g, o, n_] for (g, o), n_ in sorted(contagem.items())]),
        "\n## Critério da fase 11 (vídeos de teste do v3: minds-02, minds-07, ifce-02, ifce-04; só sinais)\n",
        "O previsto pode ser qualquer classe do modelo. Com limite de confiança.\n",
        tabela(["modelo", "amostras", "classes", "acurácia", "erros em outra base", "(outra base / entre sinais)", "F1 macro"], linhas_crit),
        "\n## Comparação no teste (sinalizadores que não aparecem no treino)\n",
        "Acurácia só nas amostras de sinais; a acurácia balanceada inclui \"nenhum sinal\". O limite de "
        "confiança foi escolhido na validação.\n",
        tabela(["modelo", "limite", "sinais (sem limite)", "sinais (com limite)"] + [b.upper() for b in bases] + ["balanceada"], linhas_cmp),
        f"\n- GRU: rejeição pelo limite (sinais que viraram \"não reconhecido\"): {pct(metricas['teste']['gru_rejeicao_sinais'])}; "
        f"confiança média dos acertos {pct(conf_acerto)}, dos erros {pct(conf_erro)}.",
        f"- GRU, só sinais: treino {pct(acc_tr)}, validação {pct(acc_va)} (diferença {pct(acc_tr - acc_va)}).\n",
    ]
    if eqt is not None:
        partes += [
            "\n## EQT (relatório próprio, fora do critério)\n",
            f"- Teste (eqt-02): acurácia {pct(eqt['acuracia'])} em {eqt['amostras']} amostras de sinais; F1 macro {pct(eqt['f1_macro'])}.",
            f"- **Erros do EQT na base errada:** {pct(eqt['fracao_eqt_em_outra_base'])} dos erros entre sinais em amostras "
            f"do EQT caem num sinal do MINDS ou do IFCE ({eqt['erros_eqt_em_outra_base']} de {eqt['erros_eqt_entre_sinais']}).",
            f"- **Erros do MINDS e do IFCE virando EQT:** {pct(eqt['fracao_minds_ifce_virando_eqt'])} dos erros entre sinais "
            f"em amostras do MINDS e do IFCE caem num sinal do EQT ({eqt['erros_minds_ifce_virando_eqt']} de "
            f"{eqt['erros_minds_ifce_entre_sinais']}).\n",
            tabela(["sinal do EQT", "acurácia (GRU)"], [[s, pct(v)] for s, v in eqt["por_sinal"].items()]),
        ]
    if synae:
        acertos = sum(s["acertou"] for s in synae)
        partes += [
            f"\n## Teste externo: Synae ({acertos} de {len(synae)} vídeos, GRU com limite)\n",
            "Um vídeo por sinal: é acerto vídeo a vídeo, e não uma porcentagem de amostra grande. BANCO e "
            "5 = CINCO ainda precisam ser conferidos por pessoa fluente.\n",
            tabela(["vídeo", "pessoa", "real", "previsto", "confiança", "acertou"],
                   [[s["video"], s["pessoa"], s["real"], s["previsto"], pct(s["confianca"]), "sim" if s["acertou"] else "não"] for s in synae]),
        ]
    partes += [
        "\n## Falsos positivos (\"nenhum sinal\" que virou sinal), GRU\n",
        falsos_positivos(y_te, pred_bruto, pred, te.origem, idx_nenhum, classes),
        "\n## Por sinal no teste (GRU com limite: precisão, recall e F1; RF: acurácia)\n",
        tabela(["sinal", "amostras", "precisão", "recall", "F1", "RF"], por_sinal),
        f"\nF1 macro (GRU, sinais do teste): {pct(metricas['teste']['gru_f1_macro'])}. Nenhuma classe é escondida.\n",
        "\n## Acurácia por sinalizador do teste (GRU, com limite)\n",
        tabela(["sinalizador", "amostras", "acurácia"], por_pessoa),
        "\n## Confusões mais frequentes (GRU, teste, com limite)\n",
        confusoes(y_te, pred, classes),
        "\n## Matriz de confusão (GRU, teste, com limite)\n",
        matriz_confusao(y_te, pred, classes),
    ]
    if len(wc):
        y_wc = indices(wc, classes)
        p_wc = aplicar_limite(prever_proba(gru, wc.matriz()), lim, idx_nenhum)
        linhas = [[c, int((y_wc == i).sum()), pct((p_wc[y_wc == i] == i).mean())] for i, c in enumerate(classes) if (y_wc == i).any()]
        partes += [
            "\n## Webcam própria (câmera comum, nunca usada no treino)\n",
            f"Acurácia geral: {pct((p_wc == y_wc).mean())} (no teste dos datasets: {pct(acc(pred, sinais))}).\n",
            tabela(["sinal", "gravações", "acurácia"], linhas),
            "\n" + matriz_confusao(y_wc, p_wc, classes),
        ]
    webcam = [rel for rel in d.listed if rel.startswith("webcam/")]
    if webcam:
        partes += secao_repouso_webcam(d.base, webcam, te, pred, idx_nenhum)
    if loso:
        log("Validação deixando um sinalizador de fora (RF, com o aumento)...")
        r = validacao_por_pessoa(sem_webcam(conjs), classes, seed, log=log)
        metricas["loso"] = {
            "pessoas": r.pessoas,
            "so_sinais": r.so_sinais,
            "com_nenhum": r.com_nenhum,
            "erros_outra_base": r.erros_outra_base,
            "erros_entre_sinais": r.erros_entre_sinais,
        }
        partes += ["\n## Random Forest, deixando um sinalizador de fora\n", texto_por_pessoa(r)]

    metricas["tempo_s"] = round(time.time() - inicio, 1)
    (saida / "relatorio.md").write_text("\n".join(partes) + "\n", encoding="utf-8")
    (saida / "metricas.json").write_text(
        json.dumps(_limpar(metricas), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    log(f"relatório e pesos em {saida}")
    log("\n".join(" | ".join(map(str, linha)) for linha in linhas_cmp))
    return metricas


def _limpar(v):
    """NaN → null, numpy → Python, para o JSON."""
    if isinstance(v, dict):
        return {k: _limpar(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_limpar(x) for x in v]
    if isinstance(v, (float, np.floating)):
        return _f(v)
    if isinstance(v, np.integer):
        return int(v)
    return v


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.treinar")
    parser.add_argument("--perfil", choices=sorted(PERFIS), default="gratuito")
    parser.add_argument("--rosto", action="store_true", help="acrescenta os blendshapes do rosto")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--sem-loso", action="store_true", help="pula a validação cruzada do RF")
    parser.add_argument("--retomar", type=Path, help="pasta de uma execução interrompida (continua a GRU)")
    args = parser.parse_args(argv)

    base = data_dir()
    d = preparar(base, args.perfil, args.rosto)
    if args.retomar:
        saida = args.retomar
        if saida.resolve().parent != (base / "execucoes").resolve():
            raise ValueError("--retomar só aceita uma pasta de SINALUME_DATA_DIR/execucoes/")
    else:
        saida = base / "execucoes" / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    executar(d, args.seed, saida, loso=not args.sem_loso, retomar=bool(args.retomar))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
