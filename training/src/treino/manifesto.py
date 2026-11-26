"""Manifesto SHA-256 dos landmarks. O treino confere tudo antes de começar e para se algo divergir."""

import hashlib
import sys
from pathlib import Path

from treino.config import data_dir

NOME = "landmarks.sha256"


class ManifestoInvalido(RuntimeError):
    pass


def caminho(base: Path) -> Path:
    return base / "manifestos" / NOME


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def ler(base: Path) -> dict[str, str]:
    path = caminho(base)
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, rel = line.split("  ", 1)
            out[rel] = digest
    return out


def registrar(base: Path, arquivo: Path) -> None:
    rel = arquivo.relative_to(base / "landmarks").as_posix()
    path = caminho(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{sha256(arquivo)}  {rel}\n")


def conferir(base: Path) -> dict[str, str]:
    """Todo arquivo listado existe e bate; nenhum .npz fora da lista. Devolve o manifesto."""
    listed = ler(base)
    if not listed:
        raise ManifestoInvalido("manifesto vazio ou ausente: rode a extração antes do treino")
    root = base / "landmarks"
    problems = []
    for rel, digest in listed.items():
        path = root / rel
        if not path.exists():
            problems.append(f"ausente: {rel}")
        elif sha256(path) != digest:
            problems.append(f"SHA-256 diferente: {rel}")
    extras = {p.relative_to(root).as_posix() for p in root.rglob("*.npz")} - listed.keys()
    problems += [f"fora do manifesto: {rel}" for rel in sorted(extras)]
    if problems:
        raise ManifestoInvalido("manifesto não confere:\n  " + "\n  ".join(problems[:20]))
    return listed


def resumo(listed: dict[str, str]) -> str:
    """SHA-256 do próprio manifesto (ordenado), para citar no relatório."""
    text = "".join(f"{d}  {r}\n" for r, d in sorted(listed.items()))
    return hashlib.sha256(text.encode()).hexdigest()


if __name__ == "__main__":
    try:
        n = len(conferir(data_dir()))
    except ManifestoInvalido as exc:
        print(exc)
        sys.exit(1)
    print(f"manifesto confere: {n} arquivos")
