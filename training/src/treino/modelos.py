"""Linha de base (Random Forest) e modelo principal (GRU), mais o salvamento em safetensors."""

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import load_file, save_file
from sklearn.ensemble import RandomForestClassifier
from torch import nn

from treino.normalizar import N_ATRIBUTOS, N_QUADROS
from treino.rotulos import NENHUM

# --- Random Forest -----------------------------------------------------------------------------------


def atributos_rf(x: np.ndarray) -> np.ndarray:
    """(N, T, F) → estatísticas no tempo (média, desvio, mínimo, máximo) + 8 quadros espaçados."""
    return np.concatenate(
        [x.mean(1), x.std(1), x.min(1), x.max(1), x[:, :: max(1, x.shape[1] // 8)].reshape(len(x), -1)], axis=1
    )


def treinar_rf(x: np.ndarray, y: np.ndarray, seed: int = 0) -> RandomForestClassifier:
    rf = RandomForestClassifier(n_estimators=300, class_weight="balanced", n_jobs=-1, random_state=seed)
    return rf.fit(atributos_rf(x), y)


# --- GRU ---------------------------------------------------------------------------------------------


class ClassificadorGRU(nn.Module):
    """GRU de 2 camadas sobre (N, N_QUADROS, N_ATRIBUTOS). Média e desvio do treino ficam dentro do
    modelo (buffers), para quem carrega os pesos não precisar repetir a padronização."""

    def __init__(self, n_classes: int, oculto: int = 128, camadas: int = 2, dropout: float = 0.3):
        super().__init__()
        self.config = {"oculto": oculto, "camadas": camadas, "dropout": dropout, "n_classes": n_classes}
        self.register_buffer("media", torch.zeros(N_ATRIBUTOS))
        self.register_buffer("desvio", torch.ones(N_ATRIBUTOS))
        self.gru = nn.GRU(N_ATRIBUTOS, oculto, num_layers=camadas, batch_first=True, dropout=dropout)
        self.saida = nn.Sequential(nn.Dropout(dropout), nn.Linear(2 * oculto, n_classes))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h, _ = self.gru((x - self.media) / self.desvio)
        return self.saida(torch.cat([h[:, -1], h.mean(1)], dim=1))


def aumentar(x: torch.Tensor, gen: torch.Generator) -> torch.Tensor:
    """Pequenas variações de escala, rotação e ruído nos pontos presentes (os ausentes ficam 0)."""
    n = len(x)
    xy = x[:, :, : N_ATRIBUTOS - 3].reshape(n, N_QUADROS, -1, 2)
    presente = (xy != 0).any(-1, keepdim=True)
    ang = (torch.rand(n, generator=gen) - 0.5) * (2 * math.pi * 10 / 360)
    esc = 0.9 + 0.2 * torch.rand(n, generator=gen)
    rot = torch.stack([torch.cos(ang), -torch.sin(ang), torch.sin(ang), torch.cos(ang)], -1).reshape(n, 1, 1, 2, 2)
    xy2 = (rot @ xy.unsqueeze(-1)).squeeze(-1) * esc.reshape(n, 1, 1, 1)
    xy2 = xy2 + 0.01 * torch.randn(xy2.shape, generator=gen)
    xy2 = torch.where(presente, xy2, torch.zeros_like(xy2))
    return torch.cat([xy2.reshape(n, N_QUADROS, -1), x[:, :, N_ATRIBUTOS - 3 :]], dim=2)


def treinar_gru(
    x_tr: np.ndarray,
    y_tr: np.ndarray,
    x_va: np.ndarray,
    y_va: np.ndarray,
    n_classes: int,
    seed: int = 0,
    epocas: int = 200,
    paciencia: int = 25,
    log=print,
) -> ClassificadorGRU:
    torch.manual_seed(seed)
    gen = torch.Generator().manual_seed(seed)
    modelo = ClassificadorGRU(n_classes)
    xt = torch.from_numpy(x_tr)
    plano = xt.reshape(-1, N_ATRIBUTOS)
    modelo.media.copy_(plano.mean(0))
    modelo.desvio.copy_(plano.std(0).clamp_min(1e-3))
    yt = torch.from_numpy(y_tr).long()
    contagem = torch.bincount(yt, minlength=n_classes).float().clamp_min(1)
    perda = nn.CrossEntropyLoss(weight=contagem.sum() / (n_classes * contagem))
    opt = torch.optim.AdamW(modelo.parameters(), lr=1e-3, weight_decay=1e-3)

    melhor, melhor_estado, sem_melhora = -1.0, None, 0
    for epoca in range(epocas):
        modelo.train()
        ordem = torch.randperm(len(xt), generator=gen)
        for i in range(0, len(ordem), 64):
            lote = ordem[i : i + 64]
            opt.zero_grad()
            perda(modelo(aumentar(xt[lote], gen)), yt[lote]).backward()
            nn.utils.clip_grad_norm_(modelo.parameters(), 1.0)
            opt.step()
        acc = acuracia_balanceada(y_va, prever_proba(modelo, x_va).argmax(1), n_classes)
        if acc > melhor:
            melhor, sem_melhora = acc, 0
            melhor_estado = {k: v.clone() for k, v in modelo.state_dict().items()}
        else:
            sem_melhora += 1
        if epoca % 10 == 0:
            log(f"  época {epoca}: validação {acc:.3f} (melhor {melhor:.3f})")
        if sem_melhora >= paciencia:
            break
    modelo.load_state_dict(melhor_estado)
    modelo.eval()
    return modelo


@torch.no_grad()
def prever_proba(modelo: ClassificadorGRU, x: np.ndarray) -> np.ndarray:
    modelo.eval()
    if len(x) == 0:
        return np.zeros((0, modelo.config["n_classes"]), dtype=np.float32)
    return torch.softmax(modelo(torch.from_numpy(x)), dim=1).numpy()


# --- Limite de confiança -----------------------------------------------------------------------------


def acuracia_balanceada(y: np.ndarray, pred: np.ndarray, n_classes: int) -> float:
    acc = [(pred[y == c] == c).mean() for c in range(n_classes) if (y == c).any()]
    return float(np.mean(acc)) if acc else 0.0


def aplicar_limite(proba: np.ndarray, limite: float, idx_nenhum: int) -> np.ndarray:
    pred = proba.argmax(1)
    pred[proba.max(1) < limite] = idx_nenhum
    return pred


def escolher_limite(proba: np.ndarray, y: np.ndarray, idx_nenhum: int, n_classes: int) -> float:
    """Limite que maximiza a acurácia balanceada na VALIDAÇÃO (nunca no teste). Empate: o menor."""
    melhor, melhor_lim = -1.0, 0.0
    for lim in np.round(np.arange(0.0, 0.96, 0.05), 2):
        acc = acuracia_balanceada(y, aplicar_limite(proba, lim, idx_nenhum), n_classes)
        if acc > melhor + 1e-9:
            melhor, melhor_lim = acc, float(lim)
    return melhor_lim


# --- Pesos -------------------------------------------------------------------------------------------


def salvar_pesos(modelo: ClassificadorGRU, destino: Path, metadados: dict) -> dict[str, str]:
    """modelo.safetensors + modelo.json + modelo.sha256 (SHA-256 dos dois)."""
    destino.mkdir(parents=True, exist_ok=True)
    pesos, meta = destino / "modelo.safetensors", destino / "modelo.json"
    estado = {k: v.contiguous() for k, v in modelo.state_dict().items()}
    save_file(estado, pesos, metadata={"formato": "sinalume-sinais", "versao": "1"})
    meta.write_text(
        json.dumps({**metadados, "arquitetura": modelo.config}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (pesos, meta)}
    (destino / "modelo.sha256").write_text("".join(f"{h}  {n}\n" for n, h in hashes.items()), encoding="utf-8")
    return hashes


def carregar_pesos(origem: Path) -> tuple[ClassificadorGRU, dict]:
    """Confere o SHA-256 antes de carregar. Sem pickle: só safetensors e JSON."""
    for line in (origem / "modelo.sha256").read_text(encoding="utf-8").splitlines():
        digest, nome = line.split("  ", 1)
        if hashlib.sha256((origem / nome).read_bytes()).hexdigest() != digest:
            raise ValueError(f"checksum não confere: {nome}")
    meta = json.loads((origem / "modelo.json").read_text(encoding="utf-8"))
    arq = meta["arquitetura"]
    modelo = ClassificadorGRU(arq["n_classes"], arq["oculto"], arq["camadas"], arq["dropout"])
    modelo.load_state_dict(load_file(origem / "modelo.safetensors"))
    modelo.eval()
    return modelo, meta


def classes_de(rotulos) -> list[str]:
    """Sinais em ordem alfabética, com "nenhum sinal" por último."""
    return sorted(set(rotulos) - {NENHUM}) + [NENHUM]
