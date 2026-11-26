"""As duas fontes de vídeo do treino, com as listas de checksum versionadas em training/checksums/.

- MINDS-Libras RGB: Zenodo 2667329 (CC BY 4.0), um zip por sinalizador, md5 publicado pelo Zenodo.
- dataset-libras do IFCE Aracati: GitHub jmsousa07/dataset-libras (CC BY 4.0), num commit fixo,
  conferido pelo hash de blob do git.

Uso: python -m treino.fontes [minds|ifce|tudo]
"""

import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from treino.baixar import Item, fetch_all, git_blob_check, md5_check
from treino.config import CHECKSUMS, data_dir

MINDS_RECORD = "2667329"
IFCE_REPO = "jmsousa07/dataset-libras"
IFCE_COMMIT = "9275f10e13d79540d2b9953411a173a93d6c361e"
IFCE_PREFIX = "workspace/images/train/"


@dataclass(frozen=True)
class Entry:
    digest: str
    size: int
    name: str


def read_list(path: Path) -> list[Entry]:
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        digest, size, name = line.split("  ", 2)
        entries.append(Entry(digest, int(size), name))
    return entries


def safe_relative(name: str) -> PurePosixPath:
    """Caminho relativo seguro (sem `..`, sem raiz, sem unidade). Anti path traversal."""
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(p in ("", ".", "..") or ":" in p or "\\" in p for p in path.parts):
        raise ValueError(f"caminho inseguro: {name!r}")
    return path


def minds_items(base: Path) -> list[Item]:
    zips = base / "minds" / "zips"
    return [
        Item(
            url=f"https://zenodo.org/records/{MINDS_RECORD}/files/{urllib.parse.quote(e.name)}?download=1",
            dest=zips / safe_relative(e.name),
            size=e.size,
            check=md5_check(e.digest),
        )
        for e in read_list(CHECKSUMS / "minds-rgb.md5")
    ]


def ifce_items(base: Path) -> list[Item]:
    videos = base / "ifce" / "videos"
    return [
        Item(
            url=f"https://raw.githubusercontent.com/{IFCE_REPO}/{IFCE_COMMIT}/"
            + urllib.parse.quote(IFCE_PREFIX + e.name),
            dest=videos / safe_relative(e.name),
            size=e.size,
            check=git_blob_check(e.digest),
        )
        for e in read_list(CHECKSUMS / "ifce-videos.sha1")
    ]


def main(argv: list[str]) -> int:
    which = argv[0] if argv else "tudo"
    if which not in ("minds", "ifce", "tudo"):
        print("uso: python -m treino.fontes [minds|ifce|tudo]")
        return 2
    base = data_dir()
    print(f"dados em {base}")
    if which in ("ifce", "tudo"):  # o IFCE é pequeno (3,8 GB): vem primeiro
        fetch_all(ifce_items(base))
    if which in ("minds", "tudo"):
        fetch_all(minds_items(base))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
