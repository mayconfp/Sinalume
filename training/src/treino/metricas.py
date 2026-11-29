"""Métricas do relatório (fase 10) e do critério de aceite da fase 11.

Tudo recebe índices de classe (y real e previsto) e, quando precisa, as probabilidades. As máscaras
escolhem o subconjunto (por exemplo, só os vídeos de teste do v3, só nas amostras de sinais).
"""

from dataclasses import dataclass

import numpy as np

TESTE_V3 = ("minds-02", "minds-07", "ifce-02", "ifce-04")
"""Os vídeos de teste do critério da fase 11: os 4 sinalizadores de teste do v3, nos 30 sinais."""
ACURACIA_V3 = 0.834
"""GRU do v3 nesses vídeos, só nos sinais, média de 5 sementes (docs/machine-learning.md)."""
QUEDA_MAXIMA = 0.02
"""O critério aceita no máximo 2 pontos abaixo do v3."""


@dataclass(frozen=True)
class Classe:
    nome: str
    amostras: int
    precisao: float
    recall: float
    f1: float


def por_classe(y: np.ndarray, pred: np.ndarray, classes: list[str], indices: list[int]) -> list[Classe]:
    """Precisão, recall e F1 de cada classe em `indices`. A precisão conta todas as previsões dessa
    classe no subconjunto (também as de amostras de outras classes)."""
    out = []
    for c in indices:
        tp = int(((pred == c) & (y == c)).sum())
        previstos, reais = int((pred == c).sum()), int((y == c).sum())
        p = tp / previstos if previstos else 0.0
        r = tp / reais if reais else 0.0
        out.append(Classe(classes[c], reais, p, r, 2 * p * r / (p + r) if p + r else 0.0))
    return out


def f1_macro(y: np.ndarray, pred: np.ndarray, classes: list[str], indices: list[int]) -> float:
    linhas = por_classe(y, pred, classes, indices)
    return float(np.mean([c.f1 for c in linhas])) if linhas else float("nan")


def erros_outra_base(y: np.ndarray, pred: np.ndarray, base_de: dict[int, str]) -> tuple[int, int]:
    """(erros em que o sinal previsto é de outra base que o real, erros entre sinais)."""
    erros = [(r, p) for r, p in zip(y, pred, strict=True) if r != p and r in base_de and p in base_de]
    return sum(base_de[r] != base_de[p] for r, p in erros), len(erros)


def fracao(a: int, b: int) -> float:
    return a / b if b else float("nan")


def rejeicao(proba: np.ndarray, limite: float) -> float:
    """Fração das amostras que viram "não reconhecido" só por causa do limite de confiança."""
    if len(proba) == 0:
        return float("nan")
    return float((proba.max(1) < limite).mean())


def confianca(proba: np.ndarray, y: np.ndarray, pred: np.ndarray) -> tuple[float, float]:
    """Confiança média (maior probabilidade) dos acertos e dos erros."""
    conf = proba.max(1) if len(proba) else np.zeros(0)
    acerto = pred == y

    def media(m):
        return float(conf[m].mean()) if m.any() else float("nan")

    return media(acerto), media(~acerto)


def criterio(
    y: np.ndarray, pred: np.ndarray, classes: list[str], base_de: dict[int, str], mascara: np.ndarray
) -> dict:
    """As três medidas do critério da fase 11 no subconjunto (os vídeos de teste do v3, só sinais):
    acurácia, fração dos erros entre sinais que caem num sinal de outra base, e F1 macro das classes
    presentes nesse subconjunto (30 no v3). O previsto pode ser qualquer classe do modelo."""
    ys, ps = y[mascara], pred[mascara]
    indices = sorted(set(ys.tolist()))
    outra, entre = erros_outra_base(ys, ps, base_de)
    return {
        "amostras": int(mascara.sum()),
        "classes": len(indices),
        "acuracia": float((ys == ps).mean()) if len(ys) else float("nan"),
        "outra_base": fracao(outra, entre),
        "erros_outra_base": outra,
        "erros_entre_sinais": entre,
        "f1_macro": f1_macro(ys, ps, classes, indices),
    }
