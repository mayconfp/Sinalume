"""Rótulos e identificação das amostras a partir dos nomes de arquivo, pelos mapas versionados."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache

from treino.config import TRAINING_ROOT

NENHUM = "_NENHUM"
"""Classe "nenhum sinal" (não é glosa: começa com _ para nunca colidir com um sinal)."""

_IFCE_ARQUIVO = re.compile(r"(?P<pessoa>[^_/]+)_(?P<sinal>.+?)_?R(?P<angulo>[123])\.mp4")
_MINDS_ARQUIVO = re.compile(
    r"Sinalizador(?P<pasta>\d\d)/Canon/(?P<num>\d\d)(?P<sinal>[A-Za-z]+)Sinalizador(?P<pessoa>\d\d)-(?P<rep>\d{1,2})\.mp4"
)


def e_video_minds(caminho: str) -> bool:
    """Só os vídeos de verdade: sem os metadados do macOS (__MACOSX/._*.mp4)."""
    return caminho.lower().endswith(".mp4") and not caminho.startswith("__MACOSX/")


def amostra_minds(caminho: str) -> Amostra:
    """`Sinalizador07/Canon/01AcontecerSinalizador07-1.mp4` → Amostra."""
    m = _MINDS_ARQUIVO.fullmatch(caminho)
    if not m:
        raise ValueError(f"nome fora do padrão do MINDS: {caminho!r}")
    if m["pasta"] != m["pessoa"] or not 1 <= int(m["pessoa"]) <= 12:
        raise ValueError(f"sinalizador inconsistente: {caminho!r}")
    sinais = mapa("minds")["sinais"]
    if m["num"] not in sinais or sinais[m["num"]][0] != m["sinal"]:
        raise ValueError(f"número e nome do sinal não concordam: {caminho!r}")
    return Amostra("minds", sinais[m["num"]][1], f"minds-{m['pessoa']}", f"rep{int(m['rep'])}")


def amostra_synae(caminho: str) -> Amostra:
    """`20724652/Ouvinte.mp4` → Amostra com o rótulo original (o nome do arquivo, sem a extensão).
    O rótulo só vira glosa no mapa da fase 9 (rotulos/synae.json); o Synae nunca cria classe nova.
    A pessoa não é descrita no registro: todas as amostras ficam como `synae` até o mapa dizer quem é."""
    registro, _, arquivo = caminho.partition("/")
    if not registro.isdigit() or "/" in arquivo or not arquivo.lower().endswith(".mp4"):
        raise ValueError(f"nome fora do padrão do Synae: {caminho!r}")
    return Amostra("synae", arquivo[: -len(".mp4")], "synae", registro)


EQT_ZIP = "Libras-EQT-UECE (RGB).zip"
_EQT_VIDEO = re.compile(r"Libras-EQT-UECE \(RGB\)/(?P<num>\d+)_(?P<rotulo>[^/]+)/(?P<pessoa>INFORMANTE \d ?)/(?P<img>IMG_\d+)\.mp4")


def eqt_isolado(caminho: str) -> bool:
    """O vídeo está numa pasta de sinal isolado do mapa (rotulos/eqt.json)? Frases ficam de fora."""
    m = _EQT_VIDEO.fullmatch(caminho)
    return bool(m) and f"{m['num']}_{m['rotulo']}" in mapa("eqt")["isolados"]


def amostra_eqt(caminho: str) -> Amostra:
    """`Libras-EQT-UECE (RGB)/91_Faltar./INFORMANTE 2/IMG_2081.mp4` → Amostra com o rótulo original da
    pasta ("Faltar."). A glosa vem do mapa na hora de carregar, depois da aprovação."""
    m = _EQT_VIDEO.fullmatch(caminho)
    if not m:
        raise ValueError(f"nome fora do padrão do EQT: {caminho!r}")
    pessoas = mapa("eqt")["pessoas"]
    if m["pessoa"] not in pessoas:
        raise ValueError(f"informante fora do mapa do EQT: {m['pessoa']!r}")
    return Amostra("eqt", m["rotulo"], pessoas[m["pessoa"]], f"{m['num']}-{m['img']}")


@dataclass(frozen=True)
class Amostra:
    origem: str  # "minds", "ifce" ou "webcam"
    sinal: str  # glosa ou NENHUM
    sinalizador: str  # código pseudônimo, ex.: "ifce-03"
    detalhe: str  # ângulo (IFCE), repetição (MINDS) ou sessão (webcam)


@cache
def mapa(nome: str) -> dict:
    return json.loads((TRAINING_ROOT / "rotulos" / f"{nome}.json").read_text(encoding="utf-8"))


def amostra_ifce(caminho: str) -> Amostra:
    """`Camarão/Ruiva_CamaraoR3.mp4` → Amostra. A pasta e o nome do arquivo têm de concordar."""
    pasta, _, arquivo = caminho.partition("/")
    m = _IFCE_ARQUIVO.fullmatch(arquivo)
    if not m:
        raise ValueError(f"nome fora do padrão do IFCE: {caminho!r}")
    sinais, pessoas = mapa("ifce")["sinais"], mapa("ifce")["sinalizadores"]
    for chave in (pasta, m["sinal"]):
        if chave not in sinais:
            raise ValueError(f"sinal fora do mapa do IFCE: {chave!r} ({caminho})")
    if sinais[pasta] != sinais[m["sinal"]]:
        raise ValueError(f"pasta e arquivo com sinais diferentes: {caminho!r}")
    if m["pessoa"] not in pessoas:
        raise ValueError(f"sinalizador fora do mapa do IFCE: {m['pessoa']!r}")
    return Amostra("ifce", sinais[pasta], pessoas[m["pessoa"]], f"R{m['angulo']}")
