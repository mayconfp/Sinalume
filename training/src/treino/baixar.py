"""Download com retomada (Range) e conferência de hash antes de aceitar o arquivo.

Só biblioteca padrão: o download pode rodar antes das dependências de treino estarem instaladas.
"""

import contextlib
import hashlib
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

CHUNK = 1024 * 1024
USER_AGENT = "sinalume-training/0.1"
RETRIES = 8


class HashMismatch(RuntimeError):
    pass


class DownloadEmAndamento(RuntimeError):
    """Outro processo já está baixando o mesmo arquivo."""


@contextlib.contextmanager
def trava(path: Path):
    """Trava exclusiva do sistema operacional, solta sozinha se o processo morrer.

    Dois downloads do mesmo arquivo escreveriam juntos no mesmo `.part` e o corromperiam.
    """
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise DownloadEmAndamento(f"{path.name}: outro processo já está baixando este arquivo") from exc
        yield
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Item:
    url: str
    dest: Path
    size: int
    check: Callable[[Path], bool]
    """Confere o arquivo completo; False apaga o arquivo e para."""


def md5_check(expected: str) -> Callable[[Path], bool]:
    def check(path: Path) -> bool:
        # md5 é o que o Zenodo publica; a autenticidade vem do HTTPS e da lista versionada.
        return file_hash(path, hashlib.md5(usedforsecurity=False)) == expected

    return check


def sha256_check(expected: str) -> Callable[[Path], bool]:
    def check(path: Path) -> bool:
        return file_hash(path, hashlib.sha256()) == expected

    return check


def git_blob_check(expected: str) -> Callable[[Path], bool]:
    """Hash de blob do git: sha1(b"blob <tamanho>\\0" + conteúdo), o mesmo que o GitHub publica."""

    def check(path: Path) -> bool:
        # SHA-1 é o formato do hash de blob do git (o publicado pelo GitHub), não uma escolha nossa.
        digest = hashlib.sha1(f"blob {path.stat().st_size}\0".encode(), usedforsecurity=False)  # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
        return file_hash(path, digest) == expected

    return check


def file_hash(path: Path, digest) -> str:
    with path.open("rb") as fh:
        while block := fh.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def _open(url: str, start: int):
    if not url.startswith("https://"):
        raise ValueError(f"só HTTPS: {url}")  # o urlopen abaixo só recebe https
    headers = {"User-Agent": USER_AGENT}
    if start:
        headers["Range"] = f"bytes={start}-"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)  # nosec B310


def fetch(item: Item, opener=_open, log=print, sleep=time.sleep) -> bool:
    """Baixa `item` para `item.dest`. Devolve True se baixou, False se já estava baixado e conferido."""
    item.dest.parent.mkdir(parents=True, exist_ok=True)
    with trava(item.dest.with_name(item.dest.name + ".lock")):
        return _fetch(item, opener, log, sleep)


def _fetch(item: Item, opener, log, sleep) -> bool:
    ok_marker = item.dest.with_name(item.dest.name + ".ok")
    if item.dest.exists() and ok_marker.exists():
        return False
    part = item.dest.with_name(item.dest.name + ".part")
    if item.dest.exists():  # baixado, mas sem a marca de conferido: confere de novo
        item.dest.replace(part)
    if part.exists() and part.stat().st_size > item.size:
        log(f"  {item.dest.name}: parcial maior que o publicado; recomeçando do zero")
        part.unlink()

    for attempt in range(1, RETRIES + 1):
        start = part.stat().st_size if part.exists() else 0
        if start >= item.size:
            break
        try:
            with opener(item.url, start) as resp:
                if start and getattr(resp, "status", 206) != 206:
                    start = 0  # o servidor ignorou o Range: recomeça
                with part.open("ab" if start else "wb") as out:
                    done, last = start, 0.0
                    while block := resp.read(CHUNK):
                        out.write(block)
                        done += len(block)
                        if time.monotonic() - last > 5:
                            last = time.monotonic()
                            log(f"  {item.dest.name}: {done / 1e9:.2f}/{item.size / 1e9:.2f} GB")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            log(f"  {item.dest.name}: falha na tentativa {attempt} ({type(exc).__name__}); retomando")
            sleep(min(60, 2**attempt))
            continue
        if part.stat().st_size >= item.size:
            break

    if not part.exists() or part.stat().st_size != item.size:
        raise RuntimeError(f"{item.dest.name}: download incompleto depois de {RETRIES} tentativas")
    if not item.check(part):
        part.unlink()
        raise HashMismatch(f"{item.dest.name}: hash não confere com o publicado; arquivo apagado")
    part.replace(item.dest)
    ok_marker.write_text("conferido\n", encoding="utf-8")
    return True


# Download em partes (plano 2 do PopSign): o servidor limita cada conexão, então um arquivo grande é
# baixado em até CONEXOES_MAX trechos ao mesmo tempo. O teto é fixo para não sobrecarregar o servidor.
CONEXOES_MAX = 4
PARTES_MIN_BYTES = 64 * 1024**2
"""Abaixo disso, uma conexão só."""


class RangeIgnorado(RuntimeError):
    """O servidor não respondeu o trecho pedido (sem 206): o download em partes não é possível."""


def _abrir_trecho(url: str, inicio: int, fim: int):
    """Abre os bytes `inicio` a `fim` (inclusive) de `url`."""
    if not url.startswith("https://"):
        raise ValueError(f"só HTTPS: {url}")  # o urlopen abaixo só recebe https
    headers = {"User-Agent": USER_AGENT, "Range": f"bytes={inicio}-{fim}"}
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)  # nosec B310


def _baixar_trecho(url: str, path: Path, inicio: int, fim: int, abrir, log, sleep) -> None:
    """Baixa um trecho para `path`, retomando de onde parou a cada falha de rede."""
    n = fim - inicio + 1
    for attempt in range(1, RETRIES + 1):
        feito = path.stat().st_size if path.exists() else 0
        if feito > n:
            path.unlink()
            feito = 0
        if feito == n:
            return
        try:
            with abrir(url, inicio + feito, fim) as resp:
                if getattr(resp, "status", None) != 206:
                    raise RangeIgnorado(f"{path.name}: o servidor ignorou o Range")
                with path.open("ab") as out:
                    while block := resp.read(CHUNK):
                        if feito + len(block) > n:
                            raise RangeIgnorado(f"{path.name}: o servidor mandou mais que o trecho pedido")
                        out.write(block)
                        feito += len(block)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            log(f"  {path.name}: falha na tentativa {attempt} ({type(exc).__name__}); retomando")
            sleep(min(60, 2**attempt))
    if not path.exists() or path.stat().st_size != n:
        raise RuntimeError(f"{path.name}: trecho incompleto depois de {RETRIES} tentativas")


def fetch_partes(
    item: Item, conexoes: int = CONEXOES_MAX, abrir=_abrir_trecho, log=print, sleep=time.sleep
) -> bool:
    """Como `fetch`, mas em até `conexoes` trechos ao mesmo tempo (nunca mais que CONEXOES_MAX). O arquivo
    só é aceito inteiro e com o hash conferido. Devolve True se baixou, False se já estava conferido."""
    conexoes = max(1, min(conexoes, CONEXOES_MAX))
    if conexoes == 1 or item.size < PARTES_MIN_BYTES:
        return fetch(item, opener=lambda url, start: abrir(url, start, item.size - 1), log=log, sleep=sleep)
    item.dest.parent.mkdir(parents=True, exist_ok=True)
    with trava(item.dest.with_name(item.dest.name + ".lock")):
        ok_marker = item.dest.with_name(item.dest.name + ".ok")
        if item.dest.exists() and ok_marker.exists():
            return False
        passo = -(-item.size // conexoes)
        trechos = [
            (item.dest.with_name(f"{item.dest.name}.part{k}"), a, min(a + passo, item.size) - 1)
            for k, a in enumerate(range(0, item.size, passo))
        ]
        with ThreadPoolExecutor(max_workers=len(trechos)) as pool:
            futuros = [pool.submit(_baixar_trecho, item.url, p, a, b, abrir, log, sleep) for p, a, b in trechos]
            for f in futuros:
                f.result()  # a primeira falha para tudo
        part = item.dest.with_name(item.dest.name + ".part")
        with part.open("wb") as out:
            for p, _, _ in trechos:
                with p.open("rb") as src:
                    shutil.copyfileobj(src, out, CHUNK)
        for p, _, _ in trechos:
            p.unlink()
        if part.stat().st_size != item.size:
            part.unlink()
            raise RuntimeError(f"{item.dest.name}: tamanho final diferente do publicado")
        if not item.check(part):
            part.unlink()
            raise HashMismatch(f"{item.dest.name}: hash não confere com o publicado; arquivo apagado")
        part.replace(item.dest)
        ok_marker.write_text("conferido\n", encoding="utf-8")
        return True

def fetch_all(items: list[Item], log=print) -> None:
    total = len(items)
    for n, item in enumerate(items, 1):
        log(f"[{n}/{total}] {item.dest.name}")
        if fetch(item, log=log):
            log(f"  {item.dest.name}: baixado e conferido")
        else:
            log(f"  {item.dest.name}: já estava baixado e conferido")
        sys.stdout.flush()
