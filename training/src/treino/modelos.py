"""Linha de base (Random Forest) e modelo principal (GRU), mais o salvamento em safetensors."""

import hashlib
import json
import math
import os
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
    """GRU de 2 camadas sobre (N, N_QUADROS, n_atributos): 101 só com mãos e corpo, 154 com o rosto cru,
    178 com o rosto v2. Média e desvio do treino ficam dentro do modelo (buffers), para quem carrega os
    pesos não precisar repetir a padronização.

    `n_sinalizadores` > 0: cabeça adversarial de sinalizador (docs/machine-learning.md, variante 3), ligada à
    representação por uma inversão de gradiente. Ela só existe no treino; na previsão, só `saida` conta.

    `rosto_estreito` > 0 (docs/machine-learning.md, B3): as colunas do rosto (de `rosto_inicio` em diante) passam
    por um codificador linear próprio de `rosto_estreito` dimensões antes da GRU; no treino, recebem
    ruído gaussiano de desvio `ruido_rosto` (nas unidades padronizadas)."""

    def __init__(
        self,
        n_classes: int,
        oculto: int = 128,
        camadas: int = 2,
        dropout: float = 0.3,
        n_atributos: int = N_ATRIBUTOS,
        n_sinalizadores: int = 0,
        rosto_estreito: int = 0,
        rosto_inicio: int = N_ATRIBUTOS,
        ruido_rosto: float = 0.0,
    ):
        super().__init__()
        self.config = {
            "oculto": oculto,
            "camadas": camadas,
            "dropout": dropout,
            "n_classes": n_classes,
            "n_atributos": n_atributos,
        }
        if n_sinalizadores:
            self.config["n_sinalizadores"] = n_sinalizadores
        self.rosto_inicio, self.ruido_rosto = rosto_inicio, ruido_rosto
        self.codificador_rosto = None
        entrada = n_atributos
        if rosto_estreito:
            self.config.update(rosto_estreito=rosto_estreito, rosto_inicio=rosto_inicio, ruido_rosto=ruido_rosto)
            self.codificador_rosto = nn.Linear(n_atributos - rosto_inicio, rosto_estreito)
            entrada = rosto_inicio + rosto_estreito
        self.register_buffer("media", torch.zeros(n_atributos))
        self.register_buffer("desvio", torch.ones(n_atributos))
        self.gru = nn.GRU(entrada, oculto, num_layers=camadas, batch_first=True, dropout=dropout)
        self.saida = nn.Sequential(nn.Dropout(dropout), nn.Linear(2 * oculto, n_classes))
        self.adversario = nn.Linear(2 * oculto, n_sinalizadores) if n_sinalizadores else None

    def representacao(self, x: torch.Tensor) -> torch.Tensor:
        """(N, 2 × oculto): o último estado e a média no tempo da GRU."""
        z = (x - self.media) / self.desvio
        if self.codificador_rosto is not None:
            maos, rosto = z[:, :, : self.rosto_inicio], z[:, :, self.rosto_inicio :]
            if self.training and self.ruido_rosto:
                rosto = rosto + self.ruido_rosto * torch.randn_like(rosto)
            z = torch.cat([maos, self.codificador_rosto(rosto)], dim=2)
        h, _ = self.gru(z)
        return torch.cat([h[:, -1], h.mean(1)], dim=1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.saida(self.representacao(x))


class _InverteGradiente(torch.autograd.Function):
    """Identidade na ida; na volta, o gradiente multiplicado por −λ (gradient reversal)."""

    @staticmethod
    def forward(ctx, x, lam: float):
        ctx.lam = lam
        return x.view_as(x)

    @staticmethod
    def backward(ctx, grad):
        return -ctx.lam * grad, None


def inverter_gradiente(x: torch.Tensor, lam: float) -> torch.Tensor:
    return _InverteGradiente.apply(x, lam)


def lambda_da_epoca(epoca: int, lambda_max: float, total: int) -> float:
    """λ(t) = λ_max · (2 / (1 + e^(−10·t/T)) − 1): começa em 0 e sobe até perto de λ_max."""
    return lambda_max * (2.0 / (1.0 + math.exp(-10.0 * epoca / total)) - 1.0)


def moddrop(x: torch.Tensor, inicio: int, p: float, gen: torch.Generator) -> torch.Tensor:
    """Zera o bloco do rosto inteiro (colunas `inicio:` em diante, com o indicador) de cada amostra com
    probabilidade `p`: a amostra fica como se o rosto não tivesse sido detectado."""
    tirar = torch.rand(len(x), generator=gen) < p
    if not tirar.any():
        return x
    x = x.clone()
    x[tirar, :, inicio:] = 0
    return x


def aumentar(x: torch.Tensor, gen: torch.Generator) -> torch.Tensor:
    """Pequenas variações de escala, rotação e ruído nos pontos presentes (os ausentes ficam 0). Só as
    coordenadas mudam; as marcas de presença e os blendshapes (com --rosto) passam como estão."""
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
    checkpoint: Path | None = None,
    retomar: bool = False,
    rosto_inicio: int | None = None,
    p_moddrop: float = 0.0,
    sinalizadores: np.ndarray | None = None,
    lambda_max: float = 0.0,
    inicial: dict[str, torch.Tensor] | None = None,
    epocas_lambda: int | None = None,
    rosto_estreito: int = 0,
    ruido_rosto: float = 0.0,
) -> ClassificadorGRU:
    """`checkpoint`: pasta onde, a cada época, ficam o checkpoint.safetensors (pesos, melhor estado,
    otimizador e geradores) e o checkpoint.json. `retomar`: continua de lá, com o mesmo resultado que
    o treino teria sem parar.

    Variante 3 de docs/machine-learning.md: `p_moddrop` > 0 zera o bloco do rosto (de `rosto_inicio` em diante)
    de cada amostra com essa probabilidade; `sinalizadores` (índice da pessoa de cada amostra) com
    `lambda_max` > 0 liga a cabeça adversarial, com λ subindo ao longo de `epocas_lambda` épocas (T;
    padrão: `epocas`).
    Variante 4: `inicial` traz os pesos da GRU do pré-treino (só `gru.*`; a saída e a cabeça são novas).
    Sem nada disso, o treino é exatamente o da fase 11 (mesmos sorteios)."""
    if p_moddrop and rosto_inicio is None:
        raise ValueError("o ModDrop precisa de rosto_inicio")
    adversario = sinalizadores is not None and lambda_max > 0
    torch.manual_seed(seed)
    gen = torch.Generator().manual_seed(seed)
    n_s = int(sinalizadores.max()) + 1 if adversario else 0
    modelo = ClassificadorGRU(
        n_classes, n_atributos=x_tr.shape[2], n_sinalizadores=n_s, rosto_estreito=rosto_estreito,
        rosto_inicio=rosto_inicio if rosto_inicio is not None else N_ATRIBUTOS, ruido_rosto=ruido_rosto,
    )
    if inicial is not None:
        gru = {k.removeprefix("gru."): v for k, v in inicial.items() if k.startswith("gru.")}
        modelo.gru.load_state_dict(gru)
    xt = torch.from_numpy(x_tr)
    plano = xt.reshape(-1, x_tr.shape[2])
    modelo.media.copy_(plano.mean(0))
    modelo.desvio.copy_(plano.std(0).clamp_min(1e-3))
    yt = torch.from_numpy(y_tr).long()
    contagem = torch.bincount(yt, minlength=n_classes).float().clamp_min(1)
    perda = nn.CrossEntropyLoss(weight=contagem.sum() / (n_classes * contagem))
    st = perda_s = None
    if adversario:
        st = torch.from_numpy(np.asarray(sinalizadores)).long()
        if len(st) != len(yt):
            raise ValueError("um sinalizador por amostra de treino")
        cont_s = torch.bincount(st, minlength=n_s).float().clamp_min(1)
        perda_s = nn.CrossEntropyLoss(weight=cont_s.sum() / (n_s * cont_s))
    opt = torch.optim.AdamW(modelo.parameters(), lr=1e-3, weight_decay=1e-3)

    melhor, melhor_estado, sem_melhora, inicio = -1.0, None, 0, 0
    if retomar and checkpoint is not None and (checkpoint / CHECKPOINT_JSON).exists():
        inicio, melhor, sem_melhora, melhor_estado = ler_checkpoint(checkpoint, modelo, opt, gen, seed)
        log(f"  retomando da época {inicio}")
    for epoca in range(inicio, epocas):
        if sem_melhora >= paciencia:
            break
        modelo.train()
        lam = lambda_da_epoca(epoca, lambda_max, epocas_lambda or epocas) if adversario else 0.0
        ordem = torch.randperm(len(xt), generator=gen)
        for i in range(0, len(ordem), 64):
            lote = ordem[i : i + 64]
            opt.zero_grad()
            xb = aumentar(xt[lote], gen)
            if p_moddrop:
                xb = moddrop(xb, rosto_inicio, p_moddrop, gen)
            if adversario:
                rep = modelo.representacao(xb)
                total = perda(modelo.saida(rep), yt[lote]) + perda_s(modelo.adversario(inverter_gradiente(rep, lam)), st[lote])
            else:
                total = perda(modelo(xb), yt[lote])
            total.backward()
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
        if checkpoint is not None:
            salvar_checkpoint(checkpoint, modelo, opt, gen, melhor_estado, epoca + 1, melhor, sem_melhora, seed, acc)
    if melhor_estado is not None:  # sem nenhuma época (epocas=0), fica o modelo inicial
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


# --- Checkpoint (safetensors e JSON; nada de .pt nem pickle) -------------------------------------------

CHECKPOINT = "checkpoint.safetensors"
CHECKPOINT_JSON = "checkpoint.json"


def salvar_checkpoint(
    pasta: Path, modelo, opt, gen: torch.Generator, melhor_estado, proxima: int, melhor: float, sem_melhora: int,
    seed: int, validacao: float,
) -> None:
    """Grava o estado depois de uma época. `proxima`: a época de onde a retomada continua."""
    pasta.mkdir(parents=True, exist_ok=True)
    tensores = {f"modelo.{k}": v.detach().contiguous() for k, v in modelo.state_dict().items()}
    if melhor_estado is not None:
        tensores.update({f"melhor.{k}": v.detach().contiguous() for k, v in melhor_estado.items()})
    estado_opt = opt.state_dict()
    for i, st in estado_opt["state"].items():
        for k, v in st.items():
            tensores[f"otim.{i}.{k}"] = torch.as_tensor(v).detach().clone().contiguous()
    tensores["gerador"] = gen.get_state()
    tensores["rng_torch"] = torch.get_rng_state()
    meta = {
        "formato": "sinalume-checkpoint",
        "versao": 1,
        "proxima_epoca": proxima,
        "melhor_validacao": melhor,
        "validacao": validacao,
        "sem_melhora": sem_melhora,
        "seed": seed,
        "param_groups": estado_opt["param_groups"],
    }
    # Cada arquivo vai para o disco (fsync) antes de substituir o anterior: se a máquina desligar no
    # meio, fica o checkpoint da época anterior, e não um arquivo com zeros.
    tmp = pasta / (CHECKPOINT + ".tmp")
    save_file(tensores, tmp, metadata={"proxima_epoca": str(proxima)})
    _no_disco(tmp)
    os.replace(tmp, pasta / CHECKPOINT)
    tmp_json = pasta / (CHECKPOINT_JSON + ".tmp")
    tmp_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _no_disco(tmp_json)
    os.replace(tmp_json, pasta / CHECKPOINT_JSON)


def _no_disco(path: Path) -> None:
    with open(path, "r+b") as f:
        os.fsync(f.fileno())


def ler_checkpoint(pasta: Path, modelo, opt, gen: torch.Generator, seed: int):
    """Restaura modelo, otimizador e geradores. Devolve (próxima época, melhor, sem_melhora, melhor_estado)."""
    from safetensors import safe_open

    try:
        meta = json.loads((pasta / CHECKPOINT_JSON).read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError("checkpoint.json ilegível (gravação interrompida?); apague a pasta do checkpoint") from e
    if not isinstance(meta, dict) or meta.get("formato") != "sinalume-checkpoint" or meta["seed"] != seed:
        raise ValueError("checkpoint de outro treino (formato ou semente diferente)")
    with safe_open(str(pasta / CHECKPOINT), framework="pt") as f:
        if (f.metadata() or {}).get("proxima_epoca") != str(meta["proxima_epoca"]):
            raise ValueError("checkpoint.safetensors e checkpoint.json são de épocas diferentes")
    t = load_file(pasta / CHECKPOINT)
    modelo.load_state_dict({k.removeprefix("modelo."): v for k, v in t.items() if k.startswith("modelo.")})
    melhor_estado = {k.removeprefix("melhor."): v for k, v in t.items() if k.startswith("melhor.")} or None
    estado: dict[int, dict] = {}
    for k, v in t.items():
        if k.startswith("otim."):
            _, i, nome = k.split(".", 2)
            estado.setdefault(int(i), {})[nome] = v
    grupos = meta["param_groups"]
    for g in grupos:
        if "betas" in g:
            g["betas"] = tuple(g["betas"])
    opt.load_state_dict({"state": estado, "param_groups": grupos})
    gen.set_state(t["gerador"])
    torch.set_rng_state(t["rng_torch"])
    return meta["proxima_epoca"], meta["melhor_validacao"], meta["sem_melhora"], melhor_estado


def carregar_pesos(origem: Path) -> tuple[ClassificadorGRU, dict]:
    """Confere o SHA-256 antes de carregar. Sem pickle: só safetensors e JSON."""
    for line in (origem / "modelo.sha256").read_text(encoding="utf-8").splitlines():
        digest, nome = line.split("  ", 1)
        if hashlib.sha256((origem / nome).read_bytes()).hexdigest() != digest:
            raise ValueError(f"checksum não confere: {nome}")
    meta = json.loads((origem / "modelo.json").read_text(encoding="utf-8"))
    arq = meta["arquitetura"]
    modelo = ClassificadorGRU(
        arq["n_classes"], arq["oculto"], arq["camadas"], arq["dropout"], arq.get("n_atributos", N_ATRIBUTOS),
        arq.get("n_sinalizadores", 0), arq.get("rosto_estreito", 0), arq.get("rosto_inicio", N_ATRIBUTOS),
        arq.get("ruido_rosto", 0.0),
    )
    modelo.load_state_dict(load_file(origem / "modelo.safetensors"))
    modelo.eval()
    return modelo, meta


def classes_de(rotulos) -> list[str]:
    """Sinais em ordem alfabética, com "nenhum sinal" por último."""
    return sorted(set(rotulos) - {NENHUM}) + [NENHUM]
