"""Extrai os landmarks dos vídeos baixados e conferidos, um .npz por vídeo, e atualiza o manifesto.

MINDS: um zip por vez é extraído em minds/tmp/ e a pasta é apagada ao terminar o zip.
Synae: os MP4 são lidos direto de synae/videos/<registro>/.
EQT: só os sinais isolados do mapa (rotulos/eqt.json) saem do zip, para eqt-uece/tmp/, com nomes
gerados aqui (os nomes do zip terminam em ponto ou espaço, que o Windows corta); a pasta é apagada no fim.
Os .npz vão para a pasta da versão atual do extrator (config.landmarks_dir), com manifesto próprio.
Extrator v4: quando o vídeo já tem .npz conferido do v3, só o rosto é refeito (blendshapes e ângulos
da cabeça, pelo recorte da cabeça); mãos, pose e tempos vêm do v3, conferidos pelo SHA-256 do manifesto
e quadro a quadro.
Slovo (pré-treino, docs/machine-learning.md): os vídeos são lidos do zip um a um, cada um copiado para um
arquivo temporário com nome gerado aqui e apagado logo depois. `--piloto N`: só N vídeos sorteados.

Uso: python -m treino.extrair [ifce|minds|synae|eqt|slovo|tudo] [--processos N] [--zip Sinalizador07.zip]
     [--piloto N]
"""

import argparse
import hashlib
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

from treino import manifesto, slovo
from treino.config import CHECKSUMS, data_dir, landmarks_dir
from treino.fontes import read_list, safe_relative
from treino.landmarks import (
    ANGULOS_CABECA,
    BLENDSHAPES,
    RECORTE_ROSTO,
    VERSAO_EXTRATOR,
    Extrator,
    ExtratorRosto,
    Sequencia,
    baixar_modelos,
    extrair,
    modelos,
    quadros_do_video,
    rosto_sobre_pontos,
)
from treino.rotulos import (
    EQT_ZIP,
    Amostra,
    amostra_eqt,
    amostra_ifce,
    amostra_minds,
    amostra_synae,
    e_video_minds,
    eqt_isolado,
)

PONTOS_DE_VERSAO = 3
"""Versão cujos pontos (mãos, pose e tempos) o extrator v4 reaproveita, refazendo só o rosto."""

VIDEO_MAX_BYTES = 2 * 1024**3
"""Nenhuma entrada de zip maior que isso é extraída (anti zip bomb; os vídeos do MINDS têm poucos MB)."""


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in ascii_text)


def destino(base: Path, amostra: Amostra) -> Path:
    nome = f"{slug(amostra.sinal)}_{slug(amostra.detalhe)}.npz"
    return landmarks_dir(base) / amostra.origem / amostra.sinalizador / nome


def salvar(dest: Path, seq, amostra: Amostra, video: str, pontos_de: dict | None = None) -> None:
    meta = {
        **asdict(amostra),
        "video": video,
        "versao_extrator": VERSAO_EXTRATOR,
        "modelos": {m.nome: m.sha256 for m in modelos().values()},
    }
    if pontos_de is not None:
        meta["pontos_de"] = pontos_de  # de onde vieram mãos, pose e tempos (passada só do rosto)
    arrays = {
        "pontos": seq.pontos,
        "tempo_ms": seq.tempo_ms,
        "largura": np.int32(seq.largura),
        "altura": np.int32(seq.altura),
    }
    if seq.rosto is not None:  # desde o extrator v2: só os blendshapes, nunca a malha do rosto
        meta["blendshapes"] = list(BLENDSHAPES)
        meta["rosto"] = {"recorte_cabeca": RECORTE_ROSTO, "modo": "IMAGE"}
        arrays["rosto"] = seq.rosto.astype(np.float32)
        arrays["rosto_detectado"] = ~np.isnan(seq.rosto).any(axis=1)
    if seq.cabeca is not None:  # desde o extrator v4: só os 3 ângulos, nunca a matriz nem a translação
        meta["cabeca"] = {"angulos": list(ANGULOS_CABECA), "unidade": "graus"}
        arrays["cabeca"] = seq.cabeca.astype(np.float32)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, **arrays, meta=np.str_(json.dumps(meta, ensure_ascii=False)))
    tmp.replace(dest)


def _processar(
    video: Path | tuple[Path, str],
    dest: Path,
    amostra: Amostra,
    nome: str,
    paths: dict[str, Path],
    anterior: tuple[Path, str] | None = None,
) -> Path:
    """`video`: o arquivo, ou (zip, membro) para ler de dentro de um zip (Slovo). `anterior`: (.npz da
    versão PONTOS_DE_VERSAO, SHA-256 do manifesto dela) para a passada só do rosto."""
    if isinstance(video, tuple):
        zip_path, membro = video
        tmp = zip_path.parent / "tmp" / f"video_{os.getpid()}.mp4"  # nome gerado aqui, um por processo
        try:
            copiar_membro(zip_path, membro, tmp)
            return _processar(tmp, dest, amostra, nome, paths, anterior)
        finally:
            tmp.unlink(missing_ok=True)
    if anterior is None:
        with Extrator(paths) as ex:
            seq = extrair(quadros_do_video(video), ex)
        salvar(dest, seq, amostra, nome)
        return dest
    path, esperado = anterior
    if manifesto.sha256(path) != esperado:
        raise ValueError(f"o .npz v{PONTOS_DE_VERSAO} não confere com o manifesto: {path.name}")
    with np.load(path, allow_pickle=False) as z:
        pontos, tempo, w, h = z["pontos"], z["tempo_ms"], int(z["largura"]), int(z["altura"])
        meta_ant = json.loads(str(z["meta"]))
    if meta_ant["video"] != nome:
        raise ValueError(f"o .npz v{PONTOS_DE_VERSAO} é de outro vídeo: {meta_ant['video']!r}")
    with ExtratorRosto(paths["face_landmarker.task"]) as ex:
        rosto, cabeca = rosto_sobre_pontos(quadros_do_video(video), pontos, tempo, w, h, ex)
    salvar(dest, Sequencia(pontos, tempo, w, h, rosto=rosto, cabeca=cabeca), amostra, nome,
           pontos_de={"versao_extrator": PONTOS_DE_VERSAO, "sha256": esperado})
    return dest


def copiar_membro(zip_path: Path, membro: str, dest: Path) -> None:
    """Copia um membro do zip para `dest` (nome gerado por quem chama), com o nome validado (anti path
    traversal) e o tamanho limitado (anti zip bomb)."""
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(membro)
        safe_relative(info.filename)  # levanta ValueError para ../, raiz, unidade
        if info.is_dir() or info.file_size > VIDEO_MAX_BYTES:
            raise ValueError(f"entrada inválida ou grande demais no zip: {info.filename}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, dest.open("wb") as fh:
            shutil.copyfileobj(src, fh, 1 << 20)


def conferir_destinos(tarefas: list[tuple[Path, Amostra, str]], base: Path) -> None:
    """Dois vídeos nunca podem cair no mesmo arquivo (um sobrescreveria o outro)."""
    vistos: dict[Path, str] = {}
    for _, amostra, nome in tarefas:
        dest = destino(base, amostra)
        if dest in vistos:
            raise ValueError(f"dois vídeos com o mesmo destino: {vistos[dest]!r} e {nome!r}")
        vistos[dest] = nome


def rodar(tarefas: list[tuple[Path, Amostra, str]], base: Path, processos: int, log=print) -> int:
    """Processa (vídeo, amostra, nome) que ainda não estão no manifesto. Devolve quantos fez."""
    conferir_destinos(tarefas, base)
    feitos = manifesto.ler(base)
    anteriores = manifesto.ler(base, PONTOS_DE_VERSAO) if VERSAO_EXTRATOR > PONTOS_DE_VERSAO else {}
    pendentes = []
    for video, amostra, nome in tarefas:
        dest = destino(base, amostra)
        rel = dest.relative_to(landmarks_dir(base)).as_posix()
        if rel not in feitos:
            ant = (landmarks_dir(base, PONTOS_DE_VERSAO) / rel, anteriores[rel]) if rel in anteriores else None
            pendentes.append((video, dest, amostra, nome, ant))
    if not pendentes:
        return 0
    paths = baixar_modelos(base / "modelos" / "mediapipe")
    with ProcessPoolExecutor(max_workers=processos) as pool:
        futures = {pool.submit(_processar, v, d, a, n, paths, ant): n for v, d, a, n, ant in pendentes}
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


ZIP32 = 1 << 32
ASSINATURA_LOCAL = b"PK\x03\x04"


def _local_confere(fp, offset: int, info: zipfile.ZipInfo) -> bool:
    """O cabeçalho local nesta posição tem a assinatura e o mesmo nome da entrada?"""
    fp.seek(offset)
    head = fp.read(30)
    if len(head) < 30 or head[:4] != ASSINATURA_LOCAL:
        return False
    tamanho_nome = int.from_bytes(head[26:28], "little")
    nome = fp.read(tamanho_nome)
    esperado = info.orig_filename.encode("utf-8" if info.flag_bits & 0x800 else "cp437")
    return nome == esperado


def corrigir_offsets(zf: zipfile.ZipFile, tamanho: int) -> None:
    """Zips do macOS acima de 4 GB gravam as posições sem zip64 (módulo 2^32), e o zipfile erra por
    múltiplos de 4 GB. Procura cada cabeçalho local nas posições possíveis e só aceita a que tem a
    assinatura e o mesmo nome; se nenhuma tiver, a entrada fica como está e o zipfile recusa.

    Com as posições corrigidas, refaz o fim de cada entrada como o zipfile faz ao abrir o arquivo,
    para a checagem de entradas sobrepostas (anti zip bomb) continuar valendo."""
    fp = zf.fp
    mudou = False
    for info in zf.filelist:
        if _local_confere(fp, info.header_offset, info):
            continue
        base = info.header_offset % ZIP32
        for offset in range(base, tamanho, ZIP32):
            if _local_confere(fp, offset, info):
                info.header_offset = offset
                mudou = True
                break
    if mudou:
        fim = zf.start_dir
        for info in sorted(zf.filelist, key=lambda i: i.header_offset, reverse=True):
            info._end_offset = fim
            fim = info.header_offset


def extrair_zip_seguro(zip_path: Path, tmp: Path) -> list[str]:
    """Extrai só os .mp4, validando cada nome (anti path traversal) e tamanho. Devolve os nomes."""
    nomes = []
    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        corrigir_offsets(zf, zip_path.stat().st_size)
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


def tarefas_synae(base: Path) -> list[tuple[Path, Amostra, str]]:
    videos = base / "synae" / "videos"
    out = []
    for e in read_list(CHECKSUMS / "synae.md5"):
        path = videos / safe_relative(e.name)
        if not path.with_name(path.name + ".ok").exists():
            raise RuntimeError(f"vídeo do Synae ainda não baixado e conferido: {e.name}")
        out.append((path, amostra_synae(e.name), e.name))
    return desempatar(out, base)


def desempatar(tarefas: list[tuple[Path, Amostra, str]], base: Path) -> list[tuple[Path, Amostra, str]]:
    """Nomes que só diferem no acento ("Avó" e "Avô", "C" e "Ç") dão o mesmo arquivo depois do slug.
    Nesses casos o detalhe ganha um resumo do nome original, que não depende da ordem da lista."""
    contagem: dict[Path, int] = {}
    for _, a, _ in tarefas:
        contagem[destino(base, a)] = contagem.get(destino(base, a), 0) + 1
    out = []
    for video, a, nome in tarefas:
        if contagem[destino(base, a)] > 1:
            resumo = hashlib.sha256(nome.encode("utf-8")).hexdigest()[:8]
            a = Amostra(a.origem, a.sinal, a.sinalizador, f"{a.detalhe}-{resumo}")
        out.append((video, a, nome))
    return out


def extrair_membros(zip_path: Path, tmp: Path, aceitar: Callable[[str], bool]) -> list[tuple[Path, str]]:
    """Extrai os membros aceitos para `tmp/video_<n>.mp4` (nome gerado aqui, nunca o do zip), com o
    nome validado (anti path traversal) e o tamanho limitado (anti zip bomb). Devolve (arquivo, nome)."""
    out = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            safe_relative(info.filename)  # levanta ValueError para ../, raiz, unidade
            if not aceitar(info.filename):
                continue
            if info.file_size > VIDEO_MAX_BYTES:
                raise ValueError(f"entrada grande demais no zip: {info.filename}")
            dest = tmp / f"video_{len(out):05d}.mp4"
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, dest.open("wb") as fh:
                shutil.copyfileobj(src, fh, 1 << 20)
            out.append((dest, info.filename))
    return out


def extrair_eqt(base: Path, processos: int, log=print) -> int:
    pasta = base / "eqt-uece"
    zip_path = pasta / EQT_ZIP
    if not zip_path.with_name(zip_path.name + ".ok").exists():
        raise RuntimeError("o zip do EQT ainda não foi baixado e conferido")
    tmp = pasta / "tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        log(f"{EQT_ZIP}: extraindo os sinais isolados")
        membros = extrair_membros(zip_path, tmp, eqt_isolado)
        tarefas = [(video, amostra_eqt(nome), f"{EQT_ZIP}/{nome}") for video, nome in membros]
        return rodar(tarefas, base, processos, log)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def extrair_minds(
    base: Path, processos: int, amostra_de: Callable[[str], Amostra], log=print, so_zip: str | None = None
) -> None:
    zips = base / "minds" / "zips"
    tmp = base / "minds" / "tmp"
    for e in read_list(CHECKSUMS / "minds-rgb.md5"):
        if so_zip and e.name != so_zip:
            continue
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


PILOTO_ROSTO = 0.90
PILOTO_OMBROS = 0.90
PILOTO_MAO = 0.80
"""Critério do piloto do Slovo (fixado em docs/machine-learning.md antes da passada): fração dos quadros com
rosto, com os dois ombros e com alguma mão, ponderada por quadro."""


def tarefas_slovo(base: Path, piloto_n: int | None = None) -> list[tuple[tuple[Path, str], Amostra, str]]:
    zip_path = base / "slovo" / slovo.SLOVO_ZIP
    if not zip_path.with_name(zip_path.name + ".ok").exists():
        raise RuntimeError("o zip do Slovo ainda não foi baixado e conferido")
    linhas = slovo.ler_anotacoes(zip_path)
    escolhidas = slovo.piloto(linhas, piloto_n) if piloto_n else slovo.sinais(linhas)
    pessoas: dict[str, str] = {}
    for x in linhas:
        if pessoas.setdefault(slovo.sinalizador(x.user_id), x.user_id) != x.user_id:
            raise ValueError("dois user_id do Slovo com o mesmo prefixo")
    with zipfile.ZipFile(zip_path) as zf:
        nomes = set(zf.namelist())
    faltam = [slovo.membro(x) for x in escolhidas if slovo.membro(x) not in nomes]
    if faltam:
        raise ValueError(f"{len(faltam)} vídeos das anotações não estão no zip (ex.: {faltam[0]})")
    return [((zip_path, slovo.membro(x)), slovo.amostra(x), f"{slovo.SLOVO_ZIP}/{slovo.membro(x)}") for x in escolhidas]


def deteccao(arquivos: list[Path]) -> dict[str, float]:
    """Frações dos quadros (ponderadas por quadro) com rosto, com os dois ombros e com alguma mão."""
    from treino.landmarks import MAO_DIR, MAO_ESQ, OMBRO_DIR, OMBRO_ESQ

    total = rosto = ombros = mao = 0
    for path in arquivos:
        with np.load(path, allow_pickle=False) as z:
            p = z["pontos"]
            total += len(p)
            rosto += int(z["rosto_detectado"].sum())
        ombros += int((~np.isnan(p[:, [OMBRO_ESQ, OMBRO_DIR], 0]).any(axis=1)).sum())
        mao += int((~np.isnan(p[:, MAO_ESQ, 0]).any(axis=1) | ~np.isnan(p[:, MAO_DIR, 0]).any(axis=1)).sum())
    return {"quadros": total, "rosto": rosto / total, "ombros": ombros / total, "mao": mao / total}


def piloto_passou(d: dict[str, float]) -> bool:
    return d["rosto"] >= PILOTO_ROSTO and d["ombros"] >= PILOTO_OMBROS and d["mao"] >= PILOTO_MAO


def extrair_slovo(base: Path, processos: int, piloto_n: int | None = None, log=print) -> int:
    tarefas = tarefas_slovo(base, piloto_n)
    feitos = rodar(tarefas, base, processos, log)
    if piloto_n:
        d = deteccao([destino(base, a) for _, a, _ in tarefas])
        log(
            f"piloto do Slovo ({len(tarefas)} vídeos, {d['quadros']} quadros): rosto {d['rosto']:.1%}, "
            f"ombros {d['ombros']:.1%}, alguma mão {d['mao']:.1%} → "
            f"{'PASSOU' if piloto_passou(d) else 'NÃO PASSOU'} (mínimos {PILOTO_ROSTO:.0%}, {PILOTO_OMBROS:.0%}, {PILOTO_MAO:.0%})"
        )
    return feitos


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.extrair")
    parser.add_argument("fonte", choices=["ifce", "minds", "synae", "eqt", "slovo", "tudo"], nargs="?", default="tudo")
    parser.add_argument("--processos", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    parser.add_argument("--zip", help="só este zip do MINDS (ex.: Sinalizador07.zip), para medir")
    parser.add_argument("--piloto", type=int, help="Slovo: só N vídeos sorteados, com o critério do piloto")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # o console do Windows (cp1252) não tem "→"
    base = data_dir()
    print(f"extrator v{VERSAO_EXTRATOR}")
    if args.fonte in ("ifce", "tudo"):
        print(f"IFCE: {rodar(tarefas_ifce(base), base, args.processos)} vídeos novos")
    if args.fonte in ("synae", "tudo"):
        print(f"Synae: {rodar(tarefas_synae(base), base, args.processos)} vídeos novos")
    if args.fonte in ("minds", "tudo"):
        extrair_minds(base, args.processos, amostra_minds, so_zip=args.zip)
    if args.fonte in ("eqt", "tudo"):
        print(f"EQT: {extrair_eqt(base, args.processos)} vídeos novos")
    if args.fonte == "slovo":  # nunca no "tudo": só para o pré-treino, com aprovação própria
        print(f"Slovo: {extrair_slovo(base, args.processos, args.piloto)} vídeos novos")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
