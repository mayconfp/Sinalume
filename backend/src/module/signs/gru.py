"""Classificador de sinais em numpy: os dois GRU do modelo adotado e a fusão (docs/machine-learning.md).

Reproduz o `ClassificadorGRU` do treino (`training/src/treino/modelos.py`) na previsão:
padronização pela média e pelo desvio do treino, GRU de várias camadas (ordem das portas do PyTorch:
reset, update, nova), o último estado e a média no tempo da última camada, a camada de saída e o softmax.
A fusão é a média ponderada dos logs (`treino.rosto_v3.fundir`), e o limite de confiança vira "nenhum
sinal" (`treino.modelos.aplicar_limite`).

Os pesos vêm de `.npz` só com arrays (`allow_pickle=False`), conferidos pelo SHA-256 antes, com as chaves
e os formatos checados contra o `signs.json`. Qualquer diferença impede o carregamento.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FORMATO = "sinalume-signs"
VERSAO_FORMATO = 1
N_ATRIBUTOS_MAOS = 101
EPS = 1e-9


class ModeloInvalido(ValueError):
    pass


def _sigmoide(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.tanh(0.5 * x))  # sem overflow para |x| grande


@dataclass(frozen=True)
class GRU:
    media: np.ndarray
    desvio: np.ndarray
    camadas: tuple[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray], ...]
    """Por camada: (W_ih, W_hh, b_ih, b_hh), com as portas na ordem do PyTorch (r, z, n)."""
    saida_w: np.ndarray
    saida_b: np.ndarray

    @property
    def n_atributos(self) -> int:
        return self.media.shape[0]

    def logits(self, x: np.ndarray) -> np.ndarray:
        """(N, T, F) → (N, classes). Conta em float64."""
        h_seq = (x.astype(np.float64) - self.media) / self.desvio
        for w_ih, w_hh, b_ih, b_hh in self.camadas:
            n_oculto = w_hh.shape[1]
            h = np.zeros((h_seq.shape[0], n_oculto))
            gi_seq = h_seq @ w_ih.T + b_ih
            saidas = []
            for t in range(h_seq.shape[1]):
                gi, gh = gi_seq[:, t], h @ w_hh.T + b_hh
                r = _sigmoide(gi[:, :n_oculto] + gh[:, :n_oculto])
                z = _sigmoide(gi[:, n_oculto : 2 * n_oculto] + gh[:, n_oculto : 2 * n_oculto])
                n = np.tanh(gi[:, 2 * n_oculto :] + r * gh[:, 2 * n_oculto :])
                h = (1.0 - z) * n + z * h
                saidas.append(h)
            h_seq = np.stack(saidas, axis=1)
        rep = np.concatenate([h_seq[:, -1], h_seq.mean(axis=1)], axis=1)
        return rep @ self.saida_w.T + self.saida_b

    def proba(self, x: np.ndarray) -> np.ndarray:
        z = self.logits(x)
        z -= z.max(axis=1, keepdims=True)
        e = np.exp(z)
        return e / e.sum(axis=1, keepdims=True)


def fundir(p_maos: np.ndarray, p_rosto: np.ndarray, w: float) -> np.ndarray:
    z = (1 - w) * np.log(p_maos + EPS) + w * np.log(p_rosto + EPS)
    z -= z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def _carregar_gru(path: Path, arq: dict) -> GRU:
    try:
        oculto, n_camadas = int(arq["oculto"]), int(arq["camadas"])
        n_classes, n_atr = int(arq["n_classes"]), int(arq["n_atributos"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ModeloInvalido(f"{path.name}: arquitetura inválida") from exc
    esperado = {"media": (n_atr,), "desvio": (n_atr,), "saida.1.weight": (n_classes, 2 * oculto),
                "saida.1.bias": (n_classes,)}
    for i in range(n_camadas):
        entrada = n_atr if i == 0 else oculto
        esperado |= {f"gru.weight_ih_l{i}": (3 * oculto, entrada), f"gru.weight_hh_l{i}": (3 * oculto, oculto),
                     f"gru.bias_ih_l{i}": (3 * oculto,), f"gru.bias_hh_l{i}": (3 * oculto,)}
    with np.load(path, allow_pickle=False) as z:
        if set(z.files) != set(esperado):
            raise ModeloInvalido(f"{path.name}: arrays diferentes dos esperados")
        a = {}
        for nome, forma in esperado.items():
            v = z[nome]
            if v.shape != forma or v.dtype != np.float32 or not np.isfinite(v).all():
                raise ModeloInvalido(f"{path.name}: {nome} com formato ou valor inválido")
            a[nome] = v.astype(np.float64)
    if (a["desvio"] <= 0).any():
        raise ModeloInvalido(f"{path.name}: desvio não positivo")
    camadas = tuple(
        (a[f"gru.weight_ih_l{i}"], a[f"gru.weight_hh_l{i}"], a[f"gru.bias_ih_l{i}"], a[f"gru.bias_hh_l{i}"])
        for i in range(n_camadas)
    )
    return GRU(a["media"], a["desvio"], camadas, a["saida.1.weight"], a["saida.1.bias"])


@dataclass(frozen=True)
class Licenca:
    fonte: str
    nome: str
    licenca: str
    registro: str


def _licencas(valor: object) -> tuple[Licenca, ...]:
    if valor is None:
        return ()
    if not isinstance(valor, list) or len(valor) > 32:
        raise ModeloInvalido("signs.json com licenças inválidas")
    saida = []
    for item in valor:
        campos = ("fonte", "nome", "licenca", "registro")
        if not isinstance(item, dict) or not all(isinstance(item.get(c), str) and len(item[c]) <= 300 for c in campos):
            raise ModeloInvalido("signs.json com licenças inválidas")
        saida.append(Licenca(*(item[c] for c in campos)))
    return tuple(saida)


@dataclass(frozen=True)
class Previsao:
    sinal: str | None
    """O sinal reconhecido, ou None ("nenhum sinal", inclusive abaixo do limite)."""
    top: tuple[tuple[str, float], ...]
    """Os 3 sinais mais prováveis (sem o "nenhum sinal"), com a probabilidade da fusão."""


@dataclass(frozen=True)
class Classificador:
    maos: GRU
    rosto: GRU
    classes: tuple[str, ...]
    nenhum: str
    peso_rosto: float
    limite: float
    n_quadros: int
    versao_normalizacao: int
    versao_rosto: int
    ao_vivo: dict
    licencas: tuple[Licenca, ...] = ()
    """As fontes de dados do treino e as licenças (`training/src/treino/fontes.py`)."""

    @property
    def n_atributos(self) -> int:
        return self.rosto.n_atributos

    def proba(self, x: np.ndarray) -> np.ndarray:
        """(N, n_quadros, 178) → probabilidades da fusão."""
        if x.ndim != 3 or x.shape[1:] != (self.n_quadros, self.n_atributos):
            raise ValueError("entrada com formato inesperado")
        return fundir(self.maos.proba(x[:, :, :N_ATRIBUTOS_MAOS]), self.rosto.proba(x), self.peso_rosto)

    def prever(self, x: np.ndarray, k: int = 3) -> Previsao:
        """Uma janela (n_quadros, 178) → a previsão com o limite de confiança."""
        p = self.proba(x[None])[0]
        i_nenhum = self.classes.index(self.nenhum)
        melhor = int(p.argmax())
        sinal = None if melhor == i_nenhum or p[melhor] < self.limite else self.classes[melhor]
        ordem = [int(i) for i in np.argsort(-p, kind="stable") if i != i_nenhum][:k]
        return Previsao(sinal, tuple((self.classes[i], float(p[i])) for i in ordem))


def carregar(pasta: Path) -> Classificador:
    """Lê `signs.json`, `maos.npz` e `rosto.npz` de `pasta` (o SHA-256 já conferido por quem chama)."""
    try:
        meta = json.loads((pasta / "signs.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ModeloInvalido("signs.json ilegível") from exc
    if meta.get("formato") != FORMATO or meta.get("versao") != VERSAO_FORMATO:
        raise ModeloInvalido("signs.json de outro formato ou versão")
    try:
        classes = tuple(str(c) for c in meta["classes"])
        nenhum = str(meta["nenhum"])
        w, limite = float(meta["peso_rosto"]), float(meta["limite"])
        n_quadros = int(meta["n_quadros"])
        arq = meta["arquitetura"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ModeloInvalido("signs.json incompleto") from exc
    if nenhum not in classes or len(set(classes)) != len(classes) or not (0 <= w <= 1) or not (0 <= limite < 1):
        raise ModeloInvalido("signs.json com valores inválidos")
    maos, rosto = _carregar_gru(pasta / "maos.npz", arq["maos"]), _carregar_gru(pasta / "rosto.npz", arq["rosto"])
    if maos.n_atributos != N_ATRIBUTOS_MAOS or rosto.n_atributos <= N_ATRIBUTOS_MAOS:
        raise ModeloInvalido("número de atributos inesperado")
    if maos.saida_b.shape != (len(classes),) or rosto.saida_b.shape != (len(classes),):
        raise ModeloInvalido("número de classes diferente do signs.json")
    return Classificador(
        maos, rosto, classes, nenhum, w, limite, n_quadros,
        int(meta["versao_normalizacao"]), int(meta["versao_rosto"]), dict(meta.get("ao_vivo", {})),
        _licencas(meta.get("licencas")),
    )
