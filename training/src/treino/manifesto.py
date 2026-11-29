"""Manifesto SHA-256 dos landmarks. O treino confere tudo antes de começar e para se algo divergir."""

import hashlib
import sys
from pathlib import Path

from treino.config import PASTAS_LANDMARKS, VERSAO_LANDMARKS, data_dir, landmarks_dir


class ManifestoInvalido(RuntimeError):
    pass


def caminho(base: Path, versao: int = VERSAO_LANDMARKS) -> Path:
    return base / "manifestos" / f"{PASTAS_LANDMARKS[versao]}.sha256"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def ler(base: Path, versao: int = VERSAO_LANDMARKS) -> dict[str, str]:
    path = caminho(base, versao)
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, rel = line.split("  ", 1)
            out[rel] = digest
    return out


def registrar(base: Path, arquivo: Path, versao: int = VERSAO_LANDMARKS) -> None:
    rel = arquivo.relative_to(landmarks_dir(base, versao)).as_posix()
    path = caminho(base, versao)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{sha256(arquivo)}  {rel}\n")


def conferir(base: Path, versao: int = VERSAO_LANDMARKS, origens: tuple[str, ...] | None = None) -> dict[str, str]:
    """Todo arquivo listado existe e bate; nenhum .npz fora da lista. Devolve o manifesto.

    `origens`: confere e devolve só estas fontes (a primeira pasta do caminho), para treinar enquanto
    outra fonte ainda está sendo extraída na mesma pasta. Sem `origens`, confere tudo."""
    listed = ler(base, versao)
    if origens is not None:
        listed = {r: h for r, h in listed.items() if r.split("/", 1)[0] in origens}
    if not listed:
        raise ManifestoInvalido("manifesto vazio ou ausente: rode a extração antes do treino")
    root = landmarks_dir(base, versao)
    problems = []
    for rel, digest in listed.items():
        path = root / rel
        if not path.exists():
            problems.append(f"ausente: {rel}")
        elif sha256(path) != digest:
            problems.append(f"SHA-256 diferente: {rel}")
    pastas = [root / o for o in origens] if origens is not None else [root]
    extras = {p.relative_to(root).as_posix() for pasta in pastas for p in pasta.rglob("*.npz")} - listed.keys()
    problems += [f"fora do manifesto: {rel}" for rel in sorted(extras)]
    if problems:
        raise ManifestoInvalido("manifesto não confere:\n  " + "\n  ".join(problems[:20]))
    return listed


def resumo(listed: dict[str, str]) -> str:
    """SHA-256 do próprio manifesto (ordenado), para citar no relatório."""
    text = "".join(f"{d}  {r}\n" for r, d in sorted(listed.items()))
    return hashlib.sha256(text.encode()).hexdigest()


if __name__ == "__main__":
    versao = int(sys.argv[1]) if len(sys.argv) > 1 else VERSAO_LANDMARKS
    try:
        n = len(conferir(data_dir(), versao))
    except ManifestoInvalido as exc:
        print(exc)
        sys.exit(1)
    print(f"manifesto v{versao} confere: {n} arquivos")
