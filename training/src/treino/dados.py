"""Carrega os landmarks conferidos pelo manifesto e monta os conjuntos de treino, validação e teste."""

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from treino.config import TRAINING_ROOT
from treino.normalizar import N_ATRIBUTOS, N_QUADROS, SequenciaVazia, normalizar, trechos_sem_maos
from treino.rotulos import NENHUM

GRUPOS = ("treino", "validacao", "teste", "webcam_sinais")


@dataclass
class Conjunto:
    x: list[np.ndarray] = field(default_factory=list)
    y: list[str] = field(default_factory=list)
    sinalizador: list[str] = field(default_factory=list)
    origem: list[str] = field(default_factory=list)
    """minds, ifce, webcam, ou <dataset>-repouso para os trechos de "nenhum sinal" tirados dos vídeos."""

    def add(self, x, y, sinalizador, origem):
        self.x.append(x)
        self.y.append(y)
        self.sinalizador.append(sinalizador)
        self.origem.append(origem)

    def matriz(self) -> np.ndarray:
        if not self.x:
            return np.zeros((0, N_QUADROS, N_ATRIBUTOS), dtype=np.float32)
        return np.stack(self.x)

    def __len__(self):
        return len(self.y)


def carregar_divisao(path: Path | None = None) -> dict:
    d = json.loads((path or TRAINING_ROOT / "divisao.json").read_text(encoding="utf-8"))
    vistos: dict[str, str] = {}
    for grupo in ("treino", "validacao", "teste"):
        for s in d[grupo]:
            if s in vistos:
                raise ValueError(f"{s} está em {vistos[s]} e em {grupo}")
            vistos[s] = grupo
    return d


def grupo_de(meta: dict, divisao: dict) -> str | None:
    if meta["origem"] == "webcam":
        if meta["sinal"] != NENHUM:
            return "webcam_sinais"
        sessao = meta["detalhe"].removeprefix("sessao-").split("-")[0]
        regras = divisao["webcam"]
        return regras["nenhum_por_sessao"].get(sessao, regras["nenhum_outras_sessoes"])
    for grupo in ("treino", "validacao", "teste"):
        if meta["sinalizador"] in divisao[grupo]:
            return grupo
    return None


def ler_npz(path: Path) -> tuple[np.ndarray, int, int, dict]:
    with np.load(path, allow_pickle=False) as z:
        return z["pontos"], int(z["largura"]), int(z["altura"]), json.loads(str(z["meta"]))


def carregar(base: Path, arquivos: list[str], divisao: dict, repouso: bool = True) -> dict[str, Conjunto]:
    """Lê cada arquivo do manifesto. `repouso`: também tira "nenhum sinal" dos trechos sem mãos."""
    conjuntos = {g: Conjunto() for g in GRUPOS}
    for rel in sorted(arquivos):
        pontos, w, h, meta = ler_npz(base / "landmarks" / rel)
        grupo = grupo_de(meta, divisao)
        if grupo is None:
            raise ValueError(f"{meta['sinalizador']} não está em divisao.json ({rel})")
        try:
            conjuntos[grupo].add(normalizar(pontos, w, h), meta["sinal"], meta["sinalizador"], meta["origem"])
        except SequenciaVazia:
            continue
        if repouso and meta["origem"] != "webcam":
            for trecho in trechos_sem_maos(pontos):
                x = normalizar(pontos[trecho], w, h, recortar=False)
                conjuntos[grupo].add(x, NENHUM, meta["sinalizador"], f"{meta['origem']}-repouso")
    return conjuntos
