"""As fontes de dados do treino, com a licença de cada uma e as listas de checksum versionadas em
training/checksums/. Cada fonte fica na sua própria pasta dentro de SINALUME_DATA_DIR.

- MINDS-Libras RGB: Zenodo 2667329 (CC BY 4.0), um zip por sinalizador, md5 publicado pelo Zenodo.
- dataset-libras do IFCE Aracati: GitHub jmsousa07/dataset-libras (CC BY 4.0), num commit fixo,
  conferido pelo hash de blob do git.
- LIBRAS-EQT-UECE, 4ª versão: Zenodo 21398895 (CC BY-NC 4.0, uso não comercial), só o RGB.zip, o
  LICENSE.txt e o README.md, md5 do Zenodo.
- Synae, Sinais da Trilha 01 a 10: 10 registros do Zenodo (CC BY 4.0), um vídeo por sinal, md5 do Zenodo.
- pt-br2libras-gloss: Mendeley Data ryj88ckjww v2 (CC BY-SA 4.0), um CSV português-glosa, SHA-256 do
  Mendeley. É texto, não vídeo: só é guardado, para a etapa de tradução.

A licença de cada fonte foi conferida no registro oficial antes do download (ver
docs/machine-learning.md). Baixar uma fonte não autoriza usá-la no treino: isso é decidido no plano.

Uso: python -m treino.fontes [minds|ifce|synae|mendeley|eqt|tudo]
"""

import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from treino.baixar import Item, fetch_all, git_blob_check, md5_check, sha256_check
from treino.config import CHECKSUMS, data_dir

MINDS_RECORD = "2667329"
IFCE_REPO = "jmsousa07/dataset-libras"
IFCE_COMMIT = "9275f10e13d79540d2b9953411a173a93d6c361e"
IFCE_PREFIX = "workspace/images/train/"
EQT_RECORD = "21398895"
MENDELEY_URL = (
    "https://data.mendeley.com/public-files/datasets/ryj88ckjww/files/"
    "69d3709a-e238-406b-9aba-04fe15410a01/file_downloaded"
)


@dataclass(frozen=True)
class Fonte:
    nome: str
    licenca: str
    """Identificador SPDX da licença conferida no registro oficial."""
    registro: str
    uso: str
    """"sinais" (vídeo para o reconhecimento) ou "glosa" (texto para a tradução)."""


FONTES = {
    "minds": Fonte("MINDS-Libras", "CC-BY-4.0", "https://doi.org/10.5281/zenodo.2667329", "sinais"),
    "ifce": Fonte(
        "dataset-libras (IFCE Aracati)",
        "CC-BY-4.0",
        "https://github.com/jmsousa07/dataset-libras/tree/9275f10e13d79540d2b9953411a173a93d6c361e",
        "sinais",
    ),
    "eqt": Fonte("LIBRAS-EQT-UECE (4ª versão)", "CC-BY-NC-4.0", "https://doi.org/10.5281/zenodo.21398895", "sinais"),
    "synae": Fonte("Synae, Sinais da Trilha 01 a 10", "CC-BY-4.0", "https://doi.org/10.5281/zenodo.20724652", "sinais"),
    "mendeley": Fonte("pt-br2libras-gloss", "CC-BY-SA-4.0", "https://doi.org/10.17632/ryj88ckjww.2", "glosa"),
    "slovo": Fonte(
        "Slovo (língua de sinais russa), vídeos 360p",
        "LicenseRef-Slovo-Public-License",  # derivada da CC BY-SA 4.0, não é Creative Commons
        "https://github.com/hukenovs/slovo",
        "pre-treino",
    ),
    "popsign": Fonte(
        "PopSign ASL v1.0 (Georgia Tech e DPAN)",
        "CC-BY-4.0",
        "https://signdata.cc.gatech.edu/view/datasets/popsign_v1_0/",
        "pre-treino",
    ),
}

AVISO_SLOVO = (
    "Pré-treinado com o Slovo (licença própria derivada da CC BY-SA 4.0, não Creative Commons, com "
    "'compartilhar igual'): os pesos não são publicados sem a análise da licença e nunca são combinados "
    "com fonte de licença não comercial."
)

PERFIS = {"cc-by": ("minds", "ifce"), "gratuito": ("minds", "ifce", "eqt")}
"""Fontes de treino de cada perfil (`--perfil` do treino). `cc-by`: só CC BY 4.0. `gratuito`: todas as
liberadas para treino, incluindo a NC (só pesquisa; o modelo adotado usa o `cc-by`). O Synae é só teste externo e
não entra em nenhum perfil."""

AVISO_NC = (
    "Treinado com fonte de licença não comercial (LIBRAS-EQT-UECE, CC BY-NC 4.0): uso não comercial. "
    "Os pesos não são publicados sem a análise da licença."
)


def licencas(perfil: str) -> list[dict[str, str]]:
    """Fonte, nome, licença e registro de cada fonte do perfil, para o modelo.json e o relatório."""
    return [
        {"fonte": f, "nome": FONTES[f].nome, "licenca": FONTES[f].licenca, "registro": FONTES[f].registro}
        for f in PERFIS[perfil]
    ]


def nao_comercial(perfil: str) -> bool:
    return any("-NC" in FONTES[f].licenca for f in PERFIS[perfil])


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


def zenodo_url(record: str, name: str) -> str:
    return f"https://zenodo.org/records/{record}/files/{urllib.parse.quote(name)}?download=1"


def eqt_items(base: Path) -> list[Item]:
    pasta = base / "eqt-uece"
    return [
        Item(zenodo_url(EQT_RECORD, e.name), pasta / safe_relative(e.name), e.size, md5_check(e.digest))
        for e in read_list(CHECKSUMS / "eqt-uece-v4.md5")
    ]


def synae_items(base: Path) -> list[Item]:
    """Nomes na lista: <registro do Zenodo>/<arquivo>."""
    videos = base / "synae" / "videos"
    out = []
    for e in read_list(CHECKSUMS / "synae.md5"):
        rel = safe_relative(e.name)
        record, arquivo = rel.parts[0], "/".join(rel.parts[1:])
        if not record.isdigit() or len(rel.parts) != 2:
            raise ValueError(f"nome fora do padrão <registro>/<arquivo>: {e.name!r}")
        out.append(Item(zenodo_url(record, arquivo), videos / rel, e.size, md5_check(e.digest)))
    return out


def mendeley_items(base: Path) -> list[Item]:
    (e,) = read_list(CHECKSUMS / "mendeley-gloss.sha256")
    return [Item(MENDELEY_URL, base / "mendeley" / safe_relative(e.name), e.size, sha256_check(e.digest))]


ITENS = {
    "ifce": ifce_items,  # o IFCE é pequeno (3,8 GB): vem antes do MINDS
    "minds": minds_items,
    "synae": synae_items,
    "mendeley": mendeley_items,
    "eqt": eqt_items,
}


def main(argv: list[str]) -> int:
    which = argv[0] if argv else "tudo"
    if which not in (*ITENS, "tudo"):
        print(f"uso: python -m treino.fontes [{'|'.join(ITENS)}|tudo]")
        return 2
    base = data_dir()
    print(f"dados em {base}")
    for nome, itens in ITENS.items():
        if which in (nome, "tudo"):
            f = FONTES[nome]
            print(f"{f.nome} ({f.licenca}, {f.registro})")
            fetch_all(itens(base))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
