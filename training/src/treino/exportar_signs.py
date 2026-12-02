"""Exporta o modelo adotado (docs/machine-learning.md: fusão 0,3) para o backend (`src/module/signs/`).

Dois GRU (o sem rosto, variante 1, e o com rosto, variante 3) viram dois `.npz` só com arrays (lidos com
`allow_pickle=False`, sem pickle) e um `signs.json` com as classes, o peso da fusão, o limite de
confiança, as versões, os SHA-256 dos `.task` do MediaPipe e as licenças. O SHA-256 de cada arquivo vai
para `backend/src/ml/checksums/signs.sha256`.

Semente (docs/machine-learning.md, regra fixada antes): a de maior acurácia da fusão na validação; empate, a menor.

Uso: python -m treino.exportar_signs
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from treino import rosto_v2
from treino.config import REPO_ROOT, data_dir
from treino.modelos import ClassificadorGRU, carregar_pesos
from treino.normalizar import N_ATRIBUTOS, N_ATRIBUTOS_ROSTO_V2, N_QUADROS, VERSAO_NORMALIZACAO, VERSAO_ROSTO

FORMATO = "sinalume-signs"
VERSAO_FORMATO = 1
ARQUIVOS = ("maos.npz", "rosto.npz", "signs.json")
DESTINO = REPO_ROOT / "backend" / "models" / "signs"
CHECKSUMS = REPO_ROOT / "backend" / "src" / "ml" / "checksums" / "signs.sha256"
AO_VIVO = {"fim_repouso_s": 0.4, "folga_s": 0.3, "max_s": 4.0}
"""Parâmetros iniciais do recorte ao vivo (docs/machine-learning.md), ajustados por medida."""


def pesos(modelo: ClassificadorGRU) -> dict[str, np.ndarray]:
    """Só o que a previsão usa: padronização, GRU e saída. A cabeça adversarial fica de fora."""
    if modelo.codificador_rosto is not None:
        raise ValueError("o modelo adotado não tem ramo do rosto estreito")
    out = {}
    for nome, t in modelo.state_dict().items():
        if nome.startswith("adversario."):
            continue
        out[nome] = t.detach().cpu().numpy().astype(np.float32)
    return out


def arquitetura(modelo: ClassificadorGRU) -> dict:
    c = modelo.config
    return {"oculto": c["oculto"], "camadas": c["camadas"], "n_classes": c["n_classes"], "n_atributos": c["n_atributos"]}


def gravar(destino: Path, maos: ClassificadorGRU, rosto: ClassificadorGRU, info: dict) -> dict[str, str]:
    """Grava os três arquivos em `destino` e devolve o SHA-256 de cada um."""
    if arquitetura(maos)["n_classes"] != arquitetura(rosto)["n_classes"]:
        raise ValueError("os dois modelos precisam ter as mesmas classes")
    destino.mkdir(parents=True, exist_ok=True)
    np.savez(destino / "maos.npz", **pesos(maos))
    np.savez(destino / "rosto.npz", **pesos(rosto))
    meta = {
        "formato": FORMATO,
        "versao": VERSAO_FORMATO,
        **info,
        "arquitetura": {"maos": arquitetura(maos), "rosto": arquitetura(rosto)},
    }
    # Bytes exatos (sempre LF), para o SHA-256 ser o mesmo em qualquer sistema
    (destino / "signs.json").write_bytes((json.dumps(meta, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    return {n: hashlib.sha256((destino / n).read_bytes()).hexdigest() for n in ARQUIVOS}


def escrever_checksums(path: Path, hashes: dict[str, str]) -> None:
    path.write_bytes("".join(f"{h} *{n}\n" for n, h in sorted(hashes.items())).encode("utf-8"))


def escolher_semente(metricas: dict[int, dict]) -> int:
    """A semente com a maior acurácia da fusão na validação; empate, a menor."""
    if not metricas:
        raise ValueError("nenhuma semente do teste final")
    return max(sorted(metricas), key=lambda s: (metricas[s]["treino_vs_validacao"]["validacao"], -s))


def peso_da_fusao(escolha: dict) -> float:
    nome, _, valor = escolha["escolhida"].partition("-")
    if nome != "fusao":
        raise ValueError(f"a configuração adotada não é uma fusão: {escolha['escolhida']}")
    return float(valor)


def exportar(base: Path, destino: Path = DESTINO, checksums: Path = CHECKSUMS, log=print) -> dict[str, str]:
    from treino import rosto_v3

    escolha = json.loads((rosto_v3.raiz(base) / "escolha.json").read_text(encoding="utf-8"))
    w = peso_da_fusao(escolha)
    pasta = rosto_v3.raiz(base) / "final" / escolha["escolhida"]
    metricas = {int(p.name.split("-")[1]): json.loads((p / "metricas.json").read_text(encoding="utf-8"))
                for p in pasta.glob("semente-*")}
    seed = escolher_semente(metricas)
    m1, meta1 = carregar_pesos(rosto_v2.raiz(base) / rosto_v2.VARIANTES[1].nome / f"semente-{seed}")
    m3, meta3 = carregar_pesos(rosto_v2.raiz(base) / rosto_v2.VARIANTES[3].nome / f"semente-{seed}")
    if meta1["classes"] != meta3["classes"]:
        raise ValueError("classes diferentes entre os dois modelos")
    if (arquitetura(m1)["n_atributos"], arquitetura(m3)["n_atributos"]) != (N_ATRIBUTOS, N_ATRIBUTOS + N_ATRIBUTOS_ROSTO_V2):
        raise ValueError("número de atributos inesperado nos modelos")
    info = {
        "classes": meta1["classes"],
        "nenhum": meta1["nenhum"],
        "peso_rosto": w,
        "limite": float(metricas[seed]["limite"]),
        "n_quadros": N_QUADROS,
        "versao_extrator": meta3["versao_extrator"],
        "versao_normalizacao": VERSAO_NORMALIZACAO,
        "versao_rosto": VERSAO_ROSTO,
        "modelos_mediapipe": meta3["modelos_mediapipe"],
        "semente": seed,
        "origem": {"maos": rosto_v2.VARIANTES[1].nome, "rosto": rosto_v2.VARIANTES[3].nome,
                   "configuracao": escolha["escolhida"]},
        "perfil": meta1["perfil"],
        "licencas": meta1["licencas"],
        "ao_vivo": AO_VIVO,
    }
    hashes = gravar(destino, m1, m3, info)
    escrever_checksums(checksums, hashes)
    log(f"exportado: semente {seed}, fusão {w}, limite {info['limite']}, {len(info['classes'])} classes")
    return hashes


def main(argv: list[str]) -> int:
    argparse.ArgumentParser(prog="python -m treino.exportar_signs").parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    exportar(data_dir())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
