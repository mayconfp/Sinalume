"""Treino e avaliação do classificador de forma da mão do alfabeto manual (um quadro, 26 letras).

As letras com movimento (Ç, H, J, K, X, Z) entram aqui pela forma da mão; o movimento é reconhecido por
regras de trajetória, fora deste modelo. O Ç usa a forma do C.

- Entrada: os .npz de landmarks-alfabeto/ (treino/alfabeto.py), conferidos pelo SHA-256 do manifesto.
- Atributos: treino/mao.py (63 números). Amostras sem z (fotos do VisuAll) ficam de fora.
- Pesos no treino: cada fonte pesa o mesmo, e dentro dela cada letra também. Assim, as fontes com
  milhares de quadros de uma pessoa não dominam o modelo.
- Avaliação: deixa uma fonte de fora (treina nas outras, testa nela), nunca divisão aleatória por
  imagem. Quadros seguidos da mesma pessoa vazariam entre treino e teste.
- Classificação: média das probabilidades da mão e do seu espelho (mesmo resultado com qualquer mão).
- Saída: SINALUME_DATA_DIR/modelos/alfabeto/<data>/ com modelo.safetensors e modelo.json (fontes,
  licenças, avaliação).

Uso: python -m treino.treinar_alfabeto [--avaliar] [--epocas 40] [--threads 4]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from treino.alfabeto import FONTES_ALFABETO, LETRAS, saida_dir
from treino.config import data_dir
from treino.manifesto import sha256
from treino.mao import N_ATRIBUTOS_MAO, VERSAO_MAO, MaoInvalida, aumentar, espelhar, normalizar_mao

CLASSES = tuple(letra for letra in LETRAS if letra != "Ç")
"""A–Z. O Ç não tem classe: é a forma do C com movimento."""
FONTES_TREINO = (
    "elainesilva", "gabrielbraga", "larissa", "gabiru420", "benchmarking", "librasign",
    "rf_libras_unificado", "rf_libras_vgdbu",
)  # fmt: skip
"""Fontes com licença explícita e pontos com z. O VisuAll (só x e y) fica para as regras de movimento. O
rf_daniel e o rf_libra_project ficam fora: fotos fechadas na mão, quase sem detecção (42 e 1 amostras)."""
PROPORCAO_PADRAO = {"gabiru420": 4 / 3, "librasign": 4 / 3}
"""Proporção suposta das fontes de pontos prontos, que não informam a imagem (webcam 4:3). O aumento com
x esticado cobre o erro dessa suposição."""


@dataclass
class Dados:
    x: np.ndarray  # (N, 63) float32
    y: np.ndarray  # (N,) int64, índice em CLASSES
    fonte: np.ndarray  # (N,) str


def carregar(base: Path, fontes: tuple[str, ...] = FONTES_TREINO) -> Dados:
    pasta = saida_dir(base)
    manifesto = json.loads((pasta / "manifesto.json").read_text(encoding="utf-8"))
    xs, ys, fs = [], [], []
    for chave in fontes:
        info = manifesto["fontes"][chave]
        arquivo = pasta / f"{chave}.npz"
        if sha256(arquivo) != info["arquivos"].get(arquivo.name):
            raise RuntimeError(f"{arquivo.name}: SHA-256 diferente do manifesto")
        with np.load(arquivo, allow_pickle=False) as d:
            pontos, letras, proporcoes = d["pontos"], d["letra"], d["proporcao"]
        for p, letra, prop in zip(pontos, letras, proporcoes, strict=True):
            if letra not in CLASSES:
                continue
            prop = float(prop) if math.isfinite(prop) else PROPORCAO_PADRAO.get(chave, math.nan)
            try:
                xs.append(normalizar_mao(p, prop))
            except MaoInvalida:
                continue
            ys.append(CLASSES.index(str(letra)))
            fs.append(chave)
    return Dados(np.stack(xs), np.array(ys, dtype=np.int64), np.array(fs))


def pesos_amostras(dados: Dados) -> np.ndarray:
    """Cada letra soma o mesmo e, dentro dela, cada fonte que tem a letra também.

    Assim uma fonte com poucas letras (ex.: só A e B) não infla essas letras, e uma fonte com muitas
    amostras de uma letra não abafa as outras fontes dela."""
    w = np.zeros(len(dados.y), dtype=np.float64)
    letras = np.unique(dados.y)
    for c in letras:
        da_letra = dados.y == c
        fontes = np.unique(dados.fonte[da_letra])
        for f in fontes:
            sel = da_letra & (dados.fonte == f)
            w[sel] = 1.0 / (len(letras) * len(fontes) * sel.sum())
    return w / w.sum()


def criar_modelo(ocultas: tuple[int, ...] = (128, 64), dropout: float = 0.2):
    import torch.nn as nn

    camadas, entrada = [], N_ATRIBUTOS_MAO
    for n in ocultas:
        camadas += [nn.Linear(entrada, n), nn.ReLU(), nn.Dropout(dropout)]
        entrada = n
    camadas.append(nn.Linear(entrada, len(CLASSES)))
    return nn.Sequential(*camadas)


def treinar(dados: Dados, epocas: int, seed: int, passos_por_epoca: int = 200, lote: int = 256):
    import torch

    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    modelo = criar_modelo()
    otimizador = torch.optim.AdamW(modelo.parameters(), lr=2e-3, weight_decay=1e-4)
    agenda = torch.optim.lr_scheduler.CosineAnnealingLR(otimizador, epocas * passos_por_epoca)
    perda = torch.nn.CrossEntropyLoss(label_smoothing=0.05)
    w = pesos_amostras(dados)
    modelo.train()
    for _ in range(epocas):
        for _ in range(passos_por_epoca):
            idx = rng.choice(len(w), lote, p=w)  # amostragem já balanceada por fonte e letra
            x = torch.from_numpy(aumentar(dados.x[idx], rng))
            y = torch.from_numpy(dados.y[idx])
            otimizador.zero_grad()
            perda(modelo(x), y).backward()
            otimizador.step()
            agenda.step()
    modelo.eval()
    return modelo


def probabilidades(modelo, x: np.ndarray) -> np.ndarray:
    """Média da mão e do espelho."""
    import torch

    with torch.no_grad():
        a = torch.softmax(modelo(torch.from_numpy(x)), dim=1)
        b = torch.softmax(modelo(torch.from_numpy(espelhar(x))), dim=1)
    return ((a + b) / 2).numpy()


def avaliar(dados: Dados, epocas: int, seed: int, log=print) -> dict:
    """Deixa uma fonte de fora por vez. Acurácia por fonte, por letra e as confusões mais comuns."""
    resultado, confusao = {}, np.zeros((len(CLASSES), len(CLASSES)), dtype=np.int64)
    for f in sorted(np.unique(dados.fonte)):
        fora = dados.fonte == f
        treino = Dados(dados.x[~fora], dados.y[~fora], dados.fonte[~fora])
        modelo = treinar(treino, epocas, seed)
        pred = probabilidades(modelo, dados.x[fora]).argmax(1)
        real = dados.y[fora]
        np.add.at(confusao, (real, pred), 1)
        por_letra = {CLASSES[c]: round(float((pred[real == c] == c).mean()), 3) for c in np.unique(real)}
        # Média por letra: as fontes têm números diferentes de cada letra.
        resultado[f] = {"amostras": int(fora.sum()), "acuracia_media_letras": round(float(np.mean(list(por_letra.values()))), 3), "por_letra": por_letra}
        log(f"  fora {f}: {resultado[f]['acuracia_media_letras']:.1%} (média das letras, {fora.sum()} amostras)")
    erros = [
        (int(confusao[i, j]), CLASSES[i], CLASSES[j])
        for i in range(len(CLASSES))
        for j in range(len(CLASSES))
        if i != j and confusao[i, j]
    ]
    total_letra = confusao.sum(1)
    return {
        "por_fonte": resultado,
        "acuracia_por_letra": {
            CLASSES[c]: round(float(confusao[c, c] / total_letra[c]), 3) for c in range(len(CLASSES)) if total_letra[c]
        },
        "confusoes": [f"{a}->{b}: {n}" for n, a, b in sorted(erros, reverse=True)[:15]],
    }


def salvar(modelo, destino: Path, metadados: dict) -> None:
    from safetensors.torch import save_file

    destino.mkdir(parents=True, exist_ok=True)
    estado = {k: v.contiguous() for k, v in modelo.state_dict().items()}
    save_file(estado, destino / "modelo.safetensors", metadata={"formato": "sinalume-alfabeto", "versao": "1"})
    metadados = {**metadados, "sha256_pesos": sha256(destino / "modelo.safetensors")}
    (destino / "modelo.json").write_text(json.dumps(metadados, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m treino.treinar_alfabeto")
    ap.add_argument("--avaliar", action="store_true", help="só a avaliação deixando uma fonte de fora")
    ap.add_argument("--epocas", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--threads", type=int, default=4)
    args = ap.parse_args(argv)
    import torch

    torch.set_num_threads(args.threads)
    base = data_dir()
    dados = carregar(base)
    contagem = {f: int((dados.fonte == f).sum()) for f in FONTES_TREINO}
    print(f"{len(dados.y)} amostras: {contagem}")
    avaliacao = avaliar(dados, args.epocas, args.seed)
    print(json.dumps({k: avaliacao[k] for k in ("acuracia_por_letra", "confusoes")}))
    if args.avaliar:
        return 0
    modelo = treinar(dados, args.epocas, args.seed)
    destino = base / "modelos" / "alfabeto" / datetime.now().strftime("%Y%m%d-%H%M%S")
    fontes = [
        {"fonte": f, "nome": FONTES_ALFABETO[f].nome, "licenca": FONTES_ALFABETO[f].licenca,
         "registro": FONTES_ALFABETO[f].registro, "so_local": FONTES_ALFABETO[f].so_local}
        for f in FONTES_TREINO
    ]  # fmt: skip
    salvar(
        modelo,
        destino,
        {
            "classes": list(CLASSES),
            "versao_mao": VERSAO_MAO,
            "arquitetura": {"entrada": N_ATRIBUTOS_MAO, "ocultas": [128, 64], "saida": len(CLASSES)},
            "epocas": args.epocas,
            "seed": args.seed,
            "fontes": fontes,
            "so_local": any(f["so_local"] for f in fontes),
            "aviso": "Contém fonte GPL-3.0 (LibraSign): só uso local; não publicar sem a análise da licença."
            if any(f["so_local"] for f in fontes)
            else "",
            "avaliacao_deixando_fonte_de_fora": avaliacao,
        },
    )
    print(f"modelo salvo em {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
