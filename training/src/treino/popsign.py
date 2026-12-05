"""PopSign ASL v1.0 (CC BY 4.0), só para pré-treino (docs/machine-learning.md).

Um `.tar` por sinal, categoria (game, non-game) e divisão (train, val, test). Cada `.tar` é baixado,
conferido pelo tamanho publicado, registrado pelo SHA-256 (confiança no primeiro uso: o PopSign não
publica hashes), tem os landmarks extraídos e é apagado com os vídeos antes do próximo. No disco fica
só um `.tar` por vez.

Nomes dos vídeos: `<estudo>.<pessoa>-<SINAL>-<data>-<n>.mp4`, dentro da pasta `<SINAL>/`. Os arquivos
saem do `.tar` com nome gerado aqui, nunca o do `.tar`.

Enquanto os pontos de um pacote são extraídos, o seguinte já é baixado (no disco ficam no máximo dois
pacotes). Entre pacotes, depois de 4 h de trabalho, uma pausa de 20 min para a máquina esfriar.

Uso: python -m treino.popsign piloto [--processos N]
     python -m treino.popsign piloto2 [--processos N]
     python -m treino.popsign extrair [--sinais A B ...] [--processos N]
"""

import argparse
import hashlib
import random
import re
import shutil
import sys
import tarfile
import time
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from treino import baixar, manifesto
from treino.fontes import safe_relative
from treino.rotulos import Amostra

BASE_URL = "https://signdata.cc.gatech.edu/data/popsign_v1_0"
CATEGORIAS = ("game", "non-game")
DIVISOES = ("train", "val", "test")
SEMENTE_PILOTO = 2026
N_PILOTO = 5
SEMENTE_PILOTO_2 = 2027
"""Piloto 2 (plano 2 de docs/machine-learning.md): outros 5 sinais, sem os do piloto 1."""

# Critério do piloto 2, fixado antes de medir, na janela que vai ao treino (plano 2, item 1)
P2_MAO = 0.80
P2_ROSTO = 0.90
P2_OMBROS = 0.90
P2_CURTAS = 0.02
P2_SEM_MAO = 0.01

# Regra de exclusão por vídeo (plano 2, item 2)
JANELA_MIN_QUADROS = 8
BORDA_Y = 0.97
"""Mão com y acima disso está encostada na borda de baixo da imagem."""
BORDA_FRACAO = 0.20
"""Mais que essa fração dos pontos de mão da janela na borda de baixo: sinal cortado pelo enquadramento."""

PAUSA_A_CADA_S = 4 * 3600
PAUSA_S = 20 * 60
PROCESSOS = 10
CONEXOES = 4
"""Conexões por pacote; um pacote baixa por vez, então nunca mais que 4 no servidor do PopSign."""
TAR_MAX_BYTES = 8 * 1024**3
"""Nenhum `.tar` maior que isso é baixado (o maior medido tem ~2 GB)."""
VIDEO_MAX_BYTES = 200 * 1024**2
"""Nenhum vídeo maior que isso sai do `.tar` (os medidos têm de 1 a 8 MB)."""

_NOME_SINAL = re.compile(r"[A-Za-z0-9_+]{1,40}")
_LINK_TAR = re.compile(r'href="([A-Za-z0-9_+]{1,40})\.tar/?"')
_ESTUDO = re.compile(r"[A-Za-z0-9]{1,40}")
_PESSOA = re.compile(r"[0-9]{1,10}")
# Alguns vídeos terminam em "-done" (visto no piloto 2, em `will`); só esse texto fixo é aceito, e ele fica
# no `detalhe`, para não colidir com um vídeo da mesma hora sem o sufixo.
_RESTO = re.compile(r"[0-9_.]{1,40}-[0-9]{1,4}(?:-done)?")


@dataclass(frozen=True)
class Pacote:
    categoria: str
    divisao: str
    sinal: str

    @property
    def nome(self) -> str:
        return f"{self.categoria}-{self.divisao}-{self.sinal}"

    @property
    def url(self) -> str:
        return f"{BASE_URL}/{self.categoria}/{self.divisao}/{self.sinal}.tar"


def validar_sinal(sinal: str) -> str:
    if not _NOME_SINAL.fullmatch(sinal):
        raise ValueError(f"nome de sinal inválido: {sinal!r}")
    return sinal


def sinais_da_listagem(html: str) -> list[str]:
    """Os sinais de uma listagem de diretório do servidor (links `<sinal>.tar/`)."""
    return sorted(set(_LINK_TAR.findall(html)))


def _abrir(url: str, metodo: str = "GET"):
    if not url.startswith(BASE_URL + "/"):
        raise ValueError(f"fora do PopSign: {url}")  # só o servidor oficial, só HTTPS
    req = urllib.request.Request(url, method=metodo, headers={"User-Agent": baixar.USER_AGENT})
    return urllib.request.urlopen(req, timeout=60)  # nosec B310: URL fixa em HTTPS, conferida acima


def listar(categoria: str, divisao: str) -> list[str]:
    if categoria not in CATEGORIAS or divisao not in DIVISOES:
        raise ValueError(f"categoria ou divisão inválida: {categoria}/{divisao}")
    with _abrir(f"{BASE_URL}/{categoria}/{divisao}/") as resp:
        return sinais_da_listagem(resp.read(5 * 1024**2).decode("utf-8", "replace"))


def tamanho(pacote: Pacote) -> int:
    with _abrir(pacote.url, "HEAD") as resp:
        n = int(resp.headers["Content-Length"])
    if not 0 < n <= TAR_MAX_BYTES:
        raise ValueError(f"{pacote.nome}: tamanho fora do limite ({n} bytes)")
    return n


def pacotes(sinais: list[str], listas: dict[tuple[str, str], list[str]]) -> list[Pacote]:
    """Todos os pacotes publicados dos sinais pedidos (a categoria non-game não tem todos)."""
    return [
        Pacote(c, d, s)
        for s in map(validar_sinal, sinais)
        for c in CATEGORIAS
        for d in DIVISOES
        if s in listas[(c, d)]
    ]


def piloto(sinais: list[str], n: int = N_PILOTO) -> list[str]:
    return sorted(random.Random(SEMENTE_PILOTO).sample(sorted(sinais), n))


def piloto2(sinais: list[str], n: int = N_PILOTO) -> list[str]:
    restantes = sorted(set(sinais) - set(piloto(sinais)))
    return sorted(random.Random(SEMENTE_PILOTO_2).sample(restantes, n))


def amostra(membro: str, pacote: Pacote) -> Amostra:
    """`<SINAL>/<estudo>.<pessoa>-<SINAL>-<data>-<n>.mp4` → Amostra; qualquer outro formato é recusado."""
    partes = safe_relative(membro).parts
    if len(partes) != 2 or partes[0] != pacote.sinal or not partes[1].endswith(".mp4"):
        raise ValueError(f"membro fora do formato: {membro!r}")
    base = partes[1][: -len(".mp4")]
    estudo, _, resto = base.partition(".")
    pessoa, _, resto = resto.partition("-")
    prefixo = f"{pacote.sinal}-"
    if not (_ESTUDO.fullmatch(estudo) and _PESSOA.fullmatch(pessoa) and resto.startswith(prefixo)):
        raise ValueError(f"membro fora do formato: {membro!r}")
    quando = resto[len(prefixo):]
    if not _RESTO.fullmatch(quando):
        raise ValueError(f"membro fora do formato: {membro!r}")
    detalhe = f"{pacote.categoria}-{pacote.divisao}-{quando.replace('.', '_')}"
    return Amostra("popsign", pacote.sinal, f"popsign-{estudo}-{pessoa}", detalhe)


def extrair_videos(tar_path: Path, tmp: Path, pacote: Pacote) -> tuple[list[tuple[Path, Amostra, str]], bool]:
    """Os vídeos do `.tar` para `tmp/video_<n>.mp4` (nome gerado aqui), só arquivos regulares `.mp4`, com o
    nome validado (anti path traversal) e o tamanho limitado. Nunca `extractall`.

    Devolve também se o `.tar` termina no meio: há pacotes cortados no próprio servidor, como o
    `game-val-aunt` (docs/machine-learning.md). Nesse caso ficam só os vídeos inteiros; o cortado é apagado."""
    out = []
    truncado = False
    with tarfile.open(tar_path, "r:") as tf:
        membros = iter(tf)
        while True:
            try:
                m = next(membros)
            except StopIteration:
                break
            except tarfile.ReadError:
                truncado = True  # o cabeçalho do próximo membro já fica depois do corte
                break
            if m.isdir() and m.name == pacote.sinal:
                continue
            if not m.isfile():
                raise ValueError(f"{pacote.nome}: entrada que não é arquivo regular: {m.name!r}")
            a = amostra(m.name, pacote)
            if m.size > VIDEO_MAX_BYTES:
                raise ValueError(f"{pacote.nome}: vídeo grande demais: {m.name!r}")
            dest = tmp / f"video_{len(out):05d}.mp4"
            dest.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                raise ValueError(f"{pacote.nome}: entrada ilegível: {m.name!r}")
            try:
                with src, dest.open("wb") as fh:
                    shutil.copyfileobj(src, fh, 1 << 20)
            except tarfile.ReadError:
                dest.unlink(missing_ok=True)  # o vídeo cortado nunca vai para os landmarks
                truncado = True
                break
            out.append((dest, a, f"popsign_v1_0/{pacote.categoria}/{pacote.divisao}/{pacote.sinal}.tar/{m.name}"))
        # Corte no meio de um cabeçalho: o tarfile encerra sem erro. Todo .tar termina com dois blocos
        # zerados (1024 bytes); se eles não estão depois do último membro, o arquivo foi cortado.
        if not truncado and tar_path.stat().st_size - tf.offset < 2 * tarfile.BLOCKSIZE:
            truncado = True
    return out, truncado


def registrar_hash(lista: Path, pacote: Pacote, digest: str) -> None:
    """Primeiro download: registra o SHA-256; depois, o mesmo pacote precisa bater com o registrado."""
    registrados = {}
    if lista.exists():
        for linha in lista.read_text(encoding="utf-8").splitlines():
            h, _, nome = linha.partition("  ")
            registrados[nome] = h
    if pacote.nome in registrados:
        if registrados[pacote.nome] != digest:
            raise baixar.HashMismatch(f"{pacote.nome}: SHA-256 diferente do registrado no primeiro download")
        return
    lista.parent.mkdir(parents=True, exist_ok=True)
    with lista.open("a", encoding="utf-8") as fh:
        fh.write(f"{digest}  {pacote.nome}\n")


@dataclass
class Preparado:
    pacote: Pacote
    tarefas: list[tuple[Path, Amostra, str]]
    download_s: float
    pasta: Path
    truncado: bool = False


def feito(base: Path, pacote: Pacote) -> Path:
    return base / "popsign" / "feitos" / f"{pacote.nome}.ok"


def preparar(base: Path, pacote: Pacote) -> Preparado | None:
    """Baixa o pacote, confere o hash, tira os vídeos do `.tar` e apaga o `.tar`. None se já foi feito."""
    if feito(base, pacote).exists():
        return None
    pasta = base / "popsign" / "tmp" / pacote.nome
    shutil.rmtree(pasta, ignore_errors=True)
    tar_path = pasta / f"{pacote.nome}.tar"
    lista = base / "popsign" / "pacotes.sha256"

    def conferir(path: Path) -> bool:
        registrar_hash(lista, pacote, baixar.file_hash(path, hashlib.sha256()))
        return True

    try:
        t0 = time.monotonic()
        item = baixar.Item(pacote.url, tar_path, tamanho(pacote), conferir)
        baixar.fetch_partes(item, CONEXOES, log=lambda m: None)
        tarefas, truncado = extrair_videos(tar_path, pasta / "videos", pacote)
        tar_path.unlink()  # o .tar sai do disco antes da extração dos landmarks
        return Preparado(pacote, tarefas, time.monotonic() - t0, pasta, truncado)
    except BaseException:
        shutil.rmtree(pasta, ignore_errors=True)
        raise


def extrair_preparado(base: Path, prep: Preparado, processos: int, log=print) -> int:
    """Extrai os landmarks dos vídeos já tirados do `.tar`, apaga os vídeos e marca o pacote como feito."""
    from treino.extrair import rodar

    try:
        t0 = time.monotonic()
        n = rodar(prep.tarefas, base, processos, log=lambda m: None)
        dt = time.monotonic() - t0
        aviso = " (TRUNCADO NO SERVIDOR: só os vídeos inteiros)" if prep.truncado else ""
        log(f"{prep.pacote.nome}: {len(prep.tarefas)} vídeos{aviso}; download {prep.download_s:.0f} s, "
            f"landmarks {dt:.0f} s ({len(prep.tarefas) / max(dt, 1) * 60:.0f} vídeos/min)")
    finally:
        shutil.rmtree(prep.pasta, ignore_errors=True)
    marca = feito(base, prep.pacote)
    marca.parent.mkdir(parents=True, exist_ok=True)
    texto = f"truncado no servidor: {len(prep.tarefas)} vídeos inteiros\n" if prep.truncado else "feito\n"
    marca.write_text(texto, encoding="utf-8")
    return n


@dataclass
class Pausa:
    """Pausa entre pacotes depois de `a_cada_s` de trabalho (os pontos não param no meio de um pacote)."""

    a_cada_s: float = PAUSA_A_CADA_S
    duracao_s: float = PAUSA_S
    relogio: Callable[[], float] = time.monotonic
    dormir: Callable[[float], None] = time.sleep
    inicio: float | None = field(default=None)

    def talvez(self, log=print) -> bool:
        agora = self.relogio()
        if self.inicio is None:
            self.inicio = agora
            return False
        if agora - self.inicio < self.a_cada_s:
            return False
        log(f"pausa de {self.duracao_s / 60:.0f} min para a máquina esfriar ({time.strftime('%H:%M')})")
        self.dormir(self.duracao_s)
        self.inicio = self.relogio()
        return True


def rodar_pacotes(
    base: Path,
    lista: list[Pacote],
    processos: int,
    log=print,
    pausa: Pausa | None = None,
    preparar_fn: Callable[[Path, Pacote], Preparado | None] = preparar,
    extrair_fn: Callable[..., int] = extrair_preparado,
) -> int:
    """Extrai um pacote enquanto baixa o seguinte (uma thread só para o download). Devolve os vídeos novos.
    No disco ficam no máximo dois pacotes: o que está sendo extraído e o seguinte."""
    shutil.rmtree(base / "popsign" / "tmp", ignore_errors=True)  # sobras de uma rodada interrompida
    pausa = pausa or Pausa()
    total = 0
    with ThreadPoolExecutor(max_workers=1) as rede:
        proximo = rede.submit(preparar_fn, base, lista[0]) if lista else None
        for i in range(len(lista)):
            assert proximo is not None
            prep = proximo.result()
            proximo = rede.submit(preparar_fn, base, lista[i + 1]) if i + 1 < len(lista) else None
            if prep is None:
                continue
            pausa.talvez(log)
            total += extrair_fn(base, prep, processos, log)
    return total


def janela(
    pontos: np.ndarray, largura: int, altura: int, tempo_ms: np.ndarray | None
) -> tuple[np.ndarray, slice, bool]:
    """Os pontos limpos (mãos em repouso tiradas), a janela que vai ao treino e se houve alguma mão."""
    from treino.normalizar import limpar, presenca, trecho_com_maos

    lp = limpar(pontos, largura, altura, tempo_ms)
    return lp, trecho_com_maos(lp), bool(presenca(lp)[:, 1:].any())


def _motivo(lp: np.ndarray, s: slice, tem_mao: bool) -> str | None:
    from treino.landmarks import MAO_DIR, MAO_ESQ

    if not tem_mao:
        return "sem_mao"
    jan = lp[s]
    if len(jan) < JANELA_MIN_QUADROS:
        return "curta"
    ys = np.concatenate([jan[:, MAO_ESQ, 1].ravel(), jan[:, MAO_DIR, 1].ravel()])
    ys = ys[~np.isnan(ys)]
    if ys.size and (ys > BORDA_Y).mean() > BORDA_FRACAO:
        return "cortado"
    return None


def motivo_exclusao(pontos: np.ndarray, largura: int, altura: int, tempo_ms: np.ndarray | None) -> str | None:
    """Plano 2, item 2: "sem_mao", "curta", "cortado" (mão na borda de baixo) ou None (o vídeo entra)."""
    return _motivo(*janela(pontos, largura, altura, tempo_ms))


def deteccao_janela(arquivos: list[Path]) -> dict[str, float]:
    """Na janela do treino (quadros ponderados): mão, rosto e ombros; por vídeo: curtas, sem mão e cortados."""
    from treino.landmarks import MAO_DIR, MAO_ESQ, OMBRO_DIR, OMBRO_ESQ

    quadros = mao = rosto = ombros = 0
    motivos = {"curta": 0, "sem_mao": 0, "cortado": 0}
    for path in arquivos:
        with np.load(path, allow_pickle=False) as z:
            p, t = z["pontos"], z["tempo_ms"]
            w, h = int(z["largura"]), int(z["altura"])
            r = z["rosto_detectado"]
        lp, s, tem_mao = janela(p, w, h, t)
        motivo = _motivo(lp, s, tem_mao)
        if motivo is not None:
            motivos[motivo] += 1
        if not tem_mao:
            continue  # sem janela: conta só como "sem mão"
        jan = lp[s]
        quadros += len(jan)
        mao += int((~np.isnan(jan[:, MAO_ESQ, 0]).all(axis=1) | ~np.isnan(jan[:, MAO_DIR, 0]).all(axis=1)).sum())
        ombros += int((~np.isnan(jan[:, [OMBRO_ESQ, OMBRO_DIR], 0]).any(axis=1)).sum())
        rosto += int(r[s].sum())
    n = max(len(arquivos), 1)
    q = max(quadros, 1)
    return {
        "videos": len(arquivos),
        "quadros": quadros,
        "mao": mao / q,
        "rosto": rosto / q,
        "ombros": ombros / q,
        "curtas": motivos["curta"] / n,
        "sem_mao": motivos["sem_mao"] / n,
        "cortados": motivos["cortado"] / n,
    }


def piloto2_passou(d: dict[str, float]) -> bool:
    return (
        d["mao"] >= P2_MAO
        and d["rosto"] >= P2_ROSTO
        and d["ombros"] >= P2_OMBROS
        and d["curtas"] <= P2_CURTAS
        and d["sem_mao"] <= P2_SEM_MAO
    )


def listas_publicadas() -> dict[tuple[str, str], list[str]]:
    return {(c, d): listar(c, d) for c in CATEGORIAS for d in DIVISOES}


def main(argv: list[str]) -> int:
    from treino.config import data_dir, landmarks_dir
    from treino.extrair import deteccao, piloto_passou, slug

    parser = argparse.ArgumentParser(prog="python -m treino.popsign")
    parser.add_argument("acao", choices=["piloto", "piloto2", "extrair"])
    parser.add_argument("--sinais", nargs="*")
    parser.add_argument("--processos", type=int, default=PROCESSOS)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = data_dir()
    log = lambda m: print(m, flush=True)  # noqa: E731
    listas = listas_publicadas()
    todos = listas[("game", "train")]
    escolhidos = {"piloto": piloto, "piloto2": piloto2}.get(args.acao, lambda t: args.sinais or t)(todos)
    log(f"PopSign: {len(todos)} sinais publicados; {len(escolhidos)} escolhidos: {' '.join(escolhidos[:10])}")
    inicio = time.monotonic()
    total = rodar_pacotes(base, pacotes(escolhidos, listas), args.processos, log)
    log(f"PopSign: {total} vídeos novos em {(time.monotonic() - inicio) / 60:.0f} min")
    if args.acao in ("piloto", "piloto2"):
        feitos = manifesto.ler(base)
        # nome do .npz: <sinal>_<categoria>-<divisão>-...; a categoria evita confundir "a" com "a_lot"
        prefixos = tuple(f"{slug(s)}_{c}-" for s in escolhidos for c in CATEGORIAS)
        arquivos = [
            landmarks_dir(base) / rel for rel in feitos
            if rel.startswith("popsign/") and rel.rsplit("/", 1)[-1].startswith(prefixos)
        ]
    if args.acao == "piloto2":
        d = deteccao_janela(arquivos)
        log(f"piloto 2 do PopSign ({d['videos']} vídeos, {d['quadros']} quadros na janela): mão {d['mao']:.1%}, "
            f"rosto {d['rosto']:.1%}, ombros {d['ombros']:.1%}; janelas curtas {d['curtas']:.1%}, "
            f"sem mão {d['sem_mao']:.1%}, cortados {d['cortados']:.1%} → "
            f"{'PASSOU' if piloto2_passou(d) else 'NÃO PASSOU'}")
    elif args.acao == "piloto":
        d = deteccao(arquivos)
        log(f"piloto do PopSign ({len(arquivos)} vídeos, {d['quadros']} quadros): rosto {d['rosto']:.1%}, "
            f"ombros {d['ombros']:.1%}, alguma mão {d['mao']:.1%} → {'PASSOU' if piloto_passou(d) else 'NÃO PASSOU'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
