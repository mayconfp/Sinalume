"""Extrai os landmarks dos vídeos baixados e conferidos, um .npz por vídeo, e atualiza o manifesto.

MINDS: um zip por vez é extraído em minds/tmp/ e a pasta é apagada ao terminar o zip.
Uso: python -m treino.extrair [ifce|minds|tudo] [--processos N]
"""

import argparse
import json
import os
import shutil
import sys
import unicodedata
import zipfile
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path

import numpy as np

from treino import manifesto
from treino.config import CHECKSUMS, data_dir
from treino.fontes import read_list, safe_relative
from treino.landmarks import VERSAO_EXTRATOR, Extrator, baixar_modelos, extrair, modelos, quadros_do_video
from treino.rotulos import Amostra, amostra_ifce, amostra_minds, e_video_minds

VIDEO_MAX_BYTES = 2 * 1024**3
"""Nenhuma entrada de zip maior que isso é extraída (anti zip bomb; os vídeos do MINDS têm poucos MB)."""


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in ascii_text)


def destino(base: Path, amostra: Amostra) -> Path:
    nome = f"{slug(amostra.sinal)}_{slug(amostra.detalhe)}.npz"
    return base / "landmarks" / amostra.origem / amostra.sinalizador / nome


def salvar(dest: Path, seq, amostra: Amostra, video: str) -> None:
    meta = {
        **asdict(amostra),
        "video": video,
        "versao_extrator": VERSAO_EXTRATOR,
        "modelos": {m.nome: m.sha256 for m in modelos().values()},
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp.npz")
    np.savez_compressed(
        tmp,
        pontos=seq.pontos,
        tempo_ms=seq.tempo_ms,
        largura=np.int32(seq.largura),
        altura=np.int32(seq.altura),
        meta=np.str_(json.dumps(meta, ensure_ascii=False)),
    )
    tmp.replace(dest)


def _processar(video: Path, dest: Path, amostra: Amostra, nome: str, paths: dict[str, Path]) -> Path:
    with Extrator(paths) as ex:
        seq = extrair(quadros_do_video(video), ex)
    salvar(dest, seq, amostra, nome)
    return dest


def rodar(tarefas: list[tuple[Path, Amostra, str]], base: Path, processos: int, log=print) -> int:
    """Processa (vídeo, amostra, nome) que ainda não estão no manifesto. Devolve quantos fez."""
    feitos = manifesto.ler(base)
    pendentes = []
    for video, amostra, nome in tarefas:
        dest = destino(base, amostra)
        if dest.relative_to(base / "landmarks").as_posix() not in feitos:
            pendentes.append((video, dest, amostra, nome))
    if not pendentes:
        return 0
    paths = baixar_modelos(base / "modelos" / "mediapipe")
    with ProcessPoolExecutor(max_workers=processos) as pool:
        futures = {pool.submit(_processar, v, d, a, n, paths): n for v, d, a, n in pendentes}
        for i, fut in enumerate(as_completed(futures), 1):
            dest = fut.result()
            manifesto.registrar(base, dest)  # só o processo principal escreve no manifesto
            if i % 10 == 0 or i == len(pendentes):
                log(f"  {i}/{len(pendentes)} vídeos")
    return len(pendentes)


def tarefas_ifce(base: Path) -> list[tuple[Path, Amostra, str]]:
    videos = base / "ifce" / "videos"
    out = []
    for e in read_list(CHECKSUMS / "ifce-videos.sha1"):
        path = videos / safe_relative(e.name)
        if not path.with_name(path.name + ".ok").exists():
            raise RuntimeError(f"vídeo do IFCE ainda não baixado e conferido: {e.name}")
        out.append((path, amostra_ifce(e.name), e.name))
    return out


def extrair_zip_seguro(zip_path: Path, tmp: Path) -> list[str]:
    """Extrai só os .mp4, validando cada nome (anti path traversal) e tamanho. Devolve os nomes."""
    nomes = []
    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        for info in infos:
            rel = safe_relative(info.filename)  # levanta ValueError para ../, raiz, unidade
            if not e_video_minds(rel.as_posix()):
                continue
            if info.file_size > VIDEO_MAX_BYTES:
                raise ValueError(f"entrada grande demais no zip: {info.filename}")
            dest = tmp.joinpath(*rel.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, dest.open("wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            nomes.append(rel.as_posix())
    return nomes


def extrair_minds(base: Path, processos: int, amostra_de: Callable[[str], Amostra], log=print) -> None:
    zips = base / "minds" / "zips"
    tmp = base / "minds" / "tmp"
    for e in read_list(CHECKSUMS / "minds-rgb.md5"):
        zip_path = zips / safe_relative(e.name)
        if not zip_path.with_name(zip_path.name + ".ok").exists():
            log(f"{e.name}: ainda não baixado e conferido; pulando")
            continue
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        try:
            log(f"{e.name}: extraindo")
            nomes = extrair_zip_seguro(zip_path, tmp)
            tarefas = [(tmp.joinpath(*n.split("/")), amostra_de(n), f"{e.name}/{n}") for n in nomes]
            rodar(tarefas, base, processos, log)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.extrair")
    parser.add_argument("fonte", choices=["ifce", "minds", "tudo"], nargs="?", default="tudo")
    parser.add_argument("--processos", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    args = parser.parse_args(argv)
    base = data_dir()
    if args.fonte in ("ifce", "tudo"):
        print(f"IFCE: {rodar(tarefas_ifce(base), base, args.processos)} vídeos novos")
    if args.fonte in ("minds", "tudo"):
        extrair_minds(base, args.processos, amostra_minds)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
