"""Fase 11: a comparação com 5 sementes por configuração, e o relatório agregado com os critérios
registrados antes de qualquer resultado (docs/machine-learning.md).

Configurações:
- `v3-base`: perfil cc-by, sem rosto, sem a lista `excluir`. Reproduz o treino v3 para dar a referência
  das medidas que o v3 não registrou (erros em outra base e F1 macro nos vídeos de teste do v3).
- `cc-by` e `cc-by+rosto`: só fontes CC BY 4.0.
- `gratuito` e `gratuito+rosto`: com o EQT (modelo principal); com a validação deixando uma pessoa de
  fora (RF), que decide a regra do rosto.

Cada execução fica em SINALUME_DATA_DIR/comparacao/<configuração>/semente-<n>/. Uma execução com
metricas.json é pulada; uma interrompida continua do checkpoint da GRU.

Uso: python -m treino.comparar [--sementes 5] [--so gratuito+rosto ...] [--so-relatorio]
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from treino.config import data_dir
from treino.metricas import ACURACIA_V3, QUEDA_MAXIMA
from treino.treinar import executar, pct, preparar, tabela


@dataclass(frozen=True)
class Config:
    nome: str
    perfil: str
    rosto: bool
    excluir: bool = True
    loso: bool = False


CONFIGS = (
    Config("v3-base", "cc-by", False, excluir=False),
    Config("cc-by", "cc-by", False),
    Config("cc-by+rosto", "cc-by", True),
    Config("gratuito", "gratuito", False, loso=True),
    Config("gratuito+rosto", "gratuito", True, loso=True),
)


def pasta(base: Path, c: Config, seed: int) -> Path:
    return base / "comparacao" / c.nome / f"semente-{seed}"


def rodar(base: Path, configs, sementes: int, log=print) -> None:
    for c in configs:
        faltam = [s for s in range(sementes) if not (pasta(base, c, s) / "metricas.json").exists()]
        if not faltam:
            continue
        log(f"== {c.nome}: sementes {faltam}")
        d = preparar(base, c.perfil, c.rosto, excluir=c.excluir, log=log)
        for s in faltam:
            t = time.time()
            executar(d, s, pasta(base, c, s), loso=c.loso, retomar=True, log=log)
            log(f"== {c.nome}, semente {s}: {(time.time() - t) / 60:.1f} min")


def ler(base: Path, c: Config, sementes: int) -> list[dict]:
    out = []
    for s in range(sementes):
        f = pasta(base, c, s) / "metricas.json"
        if f.exists():
            out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


def _v(xs):
    return np.array([np.nan if x is None else x for x in xs], dtype=float)


def ms(xs) -> str:
    """média ± desvio (mínimo a máximo) em pontos percentuais."""
    v = _v(xs)
    v = v[~np.isnan(v)]
    if not len(v):
        return "-"
    return f"{100 * v.mean():.1f} ± {100 * v.std():.1f} ({100 * v.min():.1f} a {100 * v.max():.1f})"


def media(xs) -> float:
    v = _v(xs)
    return float(np.nanmean(v)) if (~np.isnan(v)).any() else float("nan")


def loso_por_pessoa(runs: list[dict]) -> dict[str, float]:
    """Média de cada pessoa nas sementes (só sinais)."""
    acc: dict[str, list[float]] = {}
    for r in runs:
        for p, v in zip(r["loso"]["pessoas"], r["loso"]["so_sinais"], strict=True):
            acc.setdefault(p, []).append(v)
    return {p: media(v) for p, v in acc.items()}


def relatorio(base: Path, sementes: int) -> str:
    runs = {c.nome: ler(base, c, sementes) for c in CONFIGS}
    ref = runs["v3-base"]
    partes = [
        "# Fase 11: comparação (5 sementes por configuração)\n",
        "Critérios registrados antes de qualquer resultado (docs/machine-learning.md). "
        "Medidas nos vídeos de teste do v3 (minds-02, minds-07, ifce-02, ifce-04), só nas amostras de sinais "
        "dos 30 sinais do v3, GRU com limite de confiança. Valores em %: média ± desvio (mínimo a máximo).\n",
    ]
    linhas = []
    for c in CONFIGS:
        r = runs[c.nome]
        if not r:
            continue
        for m in ("gru", "rf"):
            linhas.append(
                [c.nome, m.upper(), len(r), ms([x["criterio"][m]["acuracia"] for x in r]),
                 ms([x["criterio"][m]["outra_base"] for x in r]), ms([x["criterio"][m]["f1_macro"] for x in r])]
            )
    partes.append(tabela(["configuração", "modelo", "sementes", "acurácia", "erros em outra base", "F1 macro"], linhas))

    if ref:
        acc_min = ACURACIA_V3 - QUEDA_MAXIMA
        ref_outra = media([x["criterio"]["gru"]["outra_base"] for x in ref])
        ref_f1 = media([x["criterio"]["gru"]["f1_macro"] for x in ref])
        ref_acc = media([x["criterio"]["gru"]["acuracia"] for x in ref])
        partes += [
            "\n## Critério de aceite (GRU, médias das 5 sementes)\n",
            f"- Acurácia: no mínimo {pct(acc_min)} (v3: {pct(ACURACIA_V3)} − 2 pontos). A reprodução do v3 "
            f"(`v3-base`) deu {pct(ref_acc)}.",
            f"- Erros em outra base: não sobe em relação à `v3-base` ({pct(ref_outra)}).",
            f"- F1 macro: não cai em relação à `v3-base` ({pct(ref_f1)}).\n",
        ]
        linhas = []
        for c in CONFIGS[1:]:
            r = runs[c.nome]
            if not r:
                continue
            a = media([x["criterio"]["gru"]["acuracia"] for x in r])
            o = media([x["criterio"]["gru"]["outra_base"] for x in r])
            f = media([x["criterio"]["gru"]["f1_macro"] for x in r])
            ok = [a >= acc_min, o <= ref_outra, f >= ref_f1]
            linhas.append(
                [c.nome, f"{pct(a)} {'sim' if ok[0] else '**não**'}", f"{pct(o)} {'sim' if ok[1] else '**não**'}",
                 f"{pct(f)} {'sim' if ok[2] else '**não**'}", "**passou**" if all(ok) else "**não passou**"]
            )
        partes.append(tabela(["configuração", "acurácia", "outra base", "F1 macro", "resultado"], linhas))

    # Regra do rosto: LOSO (RF), só sinais, 5 sementes, no perfil gratuito.
    sem, com = runs["gratuito"], runs["gratuito+rosto"]
    if sem and com and all(x["loso"] for x in sem + com):
        ps, pc = loso_por_pessoa(sem), loso_por_pessoa(com)
        m_sem = media([media(x["loso"]["so_sinais"]) for x in sem])
        m_com = media([media(x["loso"]["so_sinais"]) for x in com])
        pior_sem, pior_com = min(ps, key=ps.get), min(pc, key=pc.get)
        vira = m_com > m_sem and pc[pior_com] >= ps[pior_sem]
        partes += [
            "\n## Regra do rosto (perfil gratuito, RF deixando uma pessoa de fora, só sinais)\n",
            f"- Média das pessoas, nas 5 sementes: sem rosto {pct(m_sem)}, com rosto {pct(m_com)}.",
            f"- Pior sinalizador: sem rosto {pior_sem} ({pct(ps[pior_sem])}), com rosto {pior_com} ({pct(pc[pior_com])}).",
            f"- **Condição da regra do rosto: {'cumprida' if vira else 'não cumprida'}.** A regra é condição "
            "necessária (o rosto só vira padrão se a cumprir); a adoção depende também do critério de aceite e "
            "da diferença entre treino e validação, abaixo.\n",
            tabela(["pessoa", "sem rosto", "com rosto", "diferença"],
                   [[p, pct(ps[p]), pct(pc[p]), f"{100 * (pc[p] - ps[p]):+.1f}"] for p in sorted(ps)]),
            "\nLOSO do EQT (só as 5 pessoas do EQT, fora do critério): sem rosto "
            f"{pct(media([v for p, v in ps.items() if p.startswith('eqt-')]))}, com rosto "
            f"{pct(media([v for p, v in pc.items() if p.startswith('eqt-')]))}.",
        ]

    # Atalho por pessoa: treino x validação.
    linhas = []
    for c in CONFIGS:
        r = runs[c.nome]
        if r:
            tr = media([x["treino_vs_validacao"]["treino"] for x in r])
            va = media([x["treino_vs_validacao"]["validacao"] for x in r])
            linhas.append([c.nome, pct(tr), pct(va), f"{100 * (tr - va):.1f}"])
    partes += [
        "\n## Treino x validação (GRU, só sinais; se o rosto aumentar a diferença, o modelo pode estar reconhecendo a pessoa)\n",
        tabela(["configuração", "treino", "validação", "diferença (pontos)"], linhas),
    ]

    # EQT: relatório próprio, com destaque para os erros na base errada.
    for nome in ("gratuito", "gratuito+rosto"):
        r = runs[nome]
        if not r:
            continue
        e = [x["eqt"] for x in r]
        sinais = sorted(e[0]["por_sinal"])
        partes += [
            f"\n## EQT, `{nome}` (teste: eqt-02; fora do critério)\n",
            f"- Acurácia: {ms([x['acuracia'] for x in e])}; F1 macro: {ms([x['f1_macro'] for x in e])}.",
            f"- **Erros do EQT na base errada** (erros entre sinais em amostras do EQT que caem num sinal do MINDS "
            f"ou do IFCE): {ms([x['fracao_eqt_em_outra_base'] for x in e])}.",
            f"- **Erros do MINDS e do IFCE virando EQT** (nos 4 vídeos de teste do v3): "
            f"{ms([x['fracao_minds_ifce_virando_eqt'] for x in e])}.\n",
            tabela(["sinal do EQT", "acurácia (média das sementes)"],
                   [[s, pct(media([x["por_sinal"].get(s) for x in e]))] for s in sinais]),
        ]

    # Synae: vídeo a vídeo, quantas sementes acertaram.
    linhas = []
    for c in CONFIGS:
        r = runs[c.nome]
        if not r or not r[0]["synae"]:
            continue
        for i, v in enumerate(r[0]["synae"]):
            prev = [x["synae"][i]["previsto"] for x in r]
            linhas.append([c.nome, v["video"], v["real"], f"{sum(x['synae'][i]['acertou'] for x in r)} de {len(r)}",
                           ", ".join(sorted(set(prev)))])
    if linhas:
        partes += [
            "\n## Teste externo: Synae (GRU; um vídeo por sinal; quantas sementes acertaram)\n",
            tabela(["configuração", "vídeo", "real", "acertos", "previstos"], linhas),
        ]

    tempos = [[c.nome, f"{sum(x['tempo_s'] for x in runs[c.nome]) / 60:.0f} min"] for c in CONFIGS if runs[c.nome]]
    partes += ["\n## Tempo\n", tabela(["configuração", "tempo total"], tempos)]
    return "\n".join(partes) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.comparar")
    parser.add_argument("--sementes", type=int, default=5)
    parser.add_argument("--so", nargs="*", choices=[c.nome for c in CONFIGS], help="só estas configurações")
    parser.add_argument("--so-relatorio", action="store_true", help="não treina; só refaz o relatório")
    args = parser.parse_args(argv)
    base = data_dir()
    if not args.so_relatorio:
        configs = [c for c in CONFIGS if not args.so or c.nome in args.so]
        rodar(base, configs, args.sementes)
    texto = relatorio(base, args.sementes)
    destino = base / "comparacao" / "relatorio.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8")
    print(texto)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
