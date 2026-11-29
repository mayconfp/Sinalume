"""Integridade dos vídeos baixados (fase 6): cada vídeo é aberto e decodificado até o fim.

Registra duração, quadros, fps, resolução e rotação, e lista os que falharam. Nada é apagado nem
alterado; um vídeo que não decodifica só entra na lista de falhas.

Uso: python -m treino.integridade synae
     python -m treino.integridade eqt   (lê os vídeos de dentro do zip, sem extrair para o disco)
"""

import collections
import json
import sys
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from treino.config import CHECKSUMS, data_dir
from treino.fontes import read_list, safe_relative

EXTENSOES = (".mp4", ".mov", ".m4v", ".avi", ".mkv")


@dataclass
class Video:
    nome: str
    ok: bool
    quadros: int = 0
    segundos: float = 0.0
    fps: float = 0.0
    largura: int = 0
    altura: int = 0
    rotacao: int = 0
    erro: str = ""


def conferir(nome: str, abrir) -> Video:
    """`abrir()` devolve um arquivo binário (caminho ou membro de zip)."""
    import av

    try:
        with abrir() as fh, av.open(fh) as container:
            stream = container.streams.video[0]
            quadros, ultimo, rot = 0, 0.0, 0
            for frame in container.decode(stream):
                quadros += 1
                ultimo = float(frame.time or 0.0)
                rot = int(getattr(frame, "rotation", 0) or 0)
            if quadros == 0:
                return Video(nome, False, erro="sem quadros")
            fps = (quadros - 1) / ultimo if ultimo > 0 else 0.0
            return Video(nome, True, quadros, round(ultimo, 3), round(fps, 2), stream.width, stream.height, rot)
    except Exception as exc:  # o objetivo é listar a falha, não parar
        return Video(nome, False, erro=f"{type(exc).__name__}: {exc}"[:200])


def videos_synae(base: Path):
    pasta = base / "synae" / "videos"
    for e in read_list(CHECKSUMS / "synae.md5"):
        path = pasta / safe_relative(e.name)
        yield e.name, (lambda p=path: p.open("rb"))


def videos_zip(zip_path: Path):
    """Membros de vídeo do zip, com os nomes validados (anti path traversal). Lidos sem extrair."""
    with zipfile.ZipFile(zip_path) as zf:
        nomes = [i.filename for i in zf.infolist() if not i.is_dir()]
    for nome in nomes:
        rel = safe_relative(nome)
        if rel.parts[0] == "__MACOSX" or not nome.lower().endswith(EXTENSOES):
            continue

        def abrir(n=nome):
            zf = zipfile.ZipFile(zip_path)
            return _Fechar(zf.open(n), zf)

        yield nome, abrir


class _Fechar:
    """Fecha o membro e o zip juntos."""

    def __init__(self, fh, zf):
        self.fh, self.zf = fh, zf

    def __enter__(self):
        return self.fh

    def __exit__(self, *exc):
        self.fh.close()
        self.zf.close()


def resumo(videos: list[Video]) -> dict:
    ok = [v for v in videos if v.ok]
    return {
        "videos": len(videos),
        "ok": len(ok),
        "falhas": [asdict(v) for v in videos if not v.ok],
        "quadros": sum(v.quadros for v in ok),
        "resolucoes": collections.Counter(f"{v.largura}x{v.altura} rot{v.rotacao}" for v in ok).most_common(),
        "fps": collections.Counter(round(v.fps) for v in ok).most_common(),
        "segundos_min_mediana_max": _mmm([v.segundos for v in ok]),
    }


def _mmm(valores):
    if not valores:
        return None
    s = sorted(valores)
    return [s[0], s[len(s) // 2], s[-1]]


def main(argv: list[str]) -> int:
    fonte = argv[0] if argv else ""
    base = data_dir()
    if fonte == "synae":
        itens = list(videos_synae(base))
    elif fonte == "eqt":
        itens = list(videos_zip(base / "eqt-uece" / "Libras-EQT-UECE (RGB).zip"))
    else:
        print("uso: python -m treino.integridade [synae|eqt]")
        return 2
    videos = []
    for i, (nome, abrir) in enumerate(itens, 1):
        videos.append(conferir(nome, abrir))
        if i % 50 == 0:
            print(f"  {i}/{len(itens)}", flush=True)
    saida = base / f"integridade-{fonte}.json"
    saida.write_text(
        json.dumps({"resumo": resumo(videos), "videos": [asdict(v) for v in videos]}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(json.dumps(resumo(videos), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
