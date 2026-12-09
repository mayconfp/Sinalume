"""Ferramentas do assistente (docs/adr/011-assistente-com-agno.md): lista fechada e só leitura.

Cada ferramenta lê dados que já estão na memória do processo (o vocabulário do modelo carregado, o
manifesto dos sinais do VLibras e o texto de ajuda versionado). Nenhuma escreve no banco ou no disco,
chama a rede ou executa código. Os argumentos são validados pelo Agno (tipos) e de novo aqui (tamanho e
alfabeto). O resultado vai ao modelo como dado, na mensagem da ferramenta.

O registro de cada chamada tem só o nome da ferramenta, o tempo e o número de itens: nunca os argumentos
nem o resultado (o termo buscado pode ser dado pessoal).
"""

import bisect
import functools
import json
import logging
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, get_args

from agno.tools import tool
from agno.tools.function import Function

from src.module.gloss.normalize import GLOSS_ALPHABET

logger = logging.getLogger("src.assistant")

AJUDA_FILE = Path(__file__).with_name("ajuda.md")
Tema = Literal["enquadramento", "luz", "um_sinal_por_vez", "vocabulario", "privacidade", "limitacoes"]
TEMAS: tuple[str, ...] = get_args(Tema)
MAX_TERMO = 40
MAX_RESULTADOS = 10
NOMES_DAS_FERRAMENTAS = ("listar_sinais_reconhecidos", "buscar_sinal_no_avatar", "consultar_ajuda")

# Busca sem acento: o alfabeto da glosa sem as letras acentuadas (que viram a letra base).
_ALFABETO_BUSCA = frozenset(GLOSS_ALPHABET) - frozenset("ÀÁÂÃÇÈÉÊÍÑÓÔÕÚÜ")


@functools.cache
def textos_de_ajuda() -> Mapping[str, str]:
    """As seções `## tema` do ajuda.md. Falha no carregamento se faltar ou sobrar tema."""
    secoes: dict[str, list[str]] = {}
    atual: str | None = None
    for linha in AJUDA_FILE.read_text(encoding="utf-8").splitlines():
        if linha.startswith("## "):
            atual = linha[3:].strip()
            secoes[atual] = []
        elif atual is not None:
            secoes[atual].append(linha)
    if set(secoes) != set(TEMAS):
        raise RuntimeError("ajuda.md: os temas não batem com a lista da ferramenta")
    return {tema: " ".join(" ".join(linhas).split()) for tema, linhas in secoes.items()}


def _sem_acento(texto: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFD", texto) if not unicodedata.combining(char))


def chave_de_busca(texto: str) -> str | None:
    """Texto livre → chave de busca (maiúsculas, sem acento, espaço vira "_"); None se não servir.

    Sem regex: uma passada por caractere (anti ReDoS)."""
    if not isinstance(texto, str) or len(texto) > MAX_TERMO:
        return None
    chave = _sem_acento(unicodedata.normalize("NFC", texto)).upper().strip()
    chave = "_".join(chave.split())
    if not chave or any(char not in _ALFABETO_BUSCA for char in chave):
        return None
    return chave


@dataclass(frozen=True)
class IndiceDeBusca:
    """Os nomes do VLibras ordenados pela chave sem acento, para busca exata e por prefixo (bisect)."""

    chaves: tuple[str, ...]
    nomes: tuple[str, ...]

    @classmethod
    def criar(cls, bundle_index: Mapping[str, str]) -> "IndiceDeBusca":
        pares = sorted((_sem_acento(nfc).upper(), exato) for nfc, exato in bundle_index.items())
        return cls(tuple(chave for chave, _ in pares), tuple(nome for _, nome in pares))

    def buscar(self, chave: str, limite: int = MAX_RESULTADOS) -> list[str]:
        exatos: list[str] = []
        prefixo: list[str] = []
        i = bisect.bisect_left(self.chaves, chave)
        while i < len(self.chaves) and self.chaves[i].startswith(chave) and len(exatos) + len(prefixo) < limite:
            (exatos if self.chaves[i] == chave else prefixo).append(self.nomes[i])
            i += 1
        return (exatos + prefixo)[:limite]


# Um índice por manifesto carregado (o ModelRegistry é criado uma vez por processo).
_INDICES: dict[int, tuple[Mapping[str, str], IndiceDeBusca]] = {}


def indice_de_busca(bundle_index: Mapping[str, str]) -> IndiceDeBusca:
    guardado = _INDICES.get(id(bundle_index))
    if guardado is None or guardado[0] is not bundle_index:
        guardado = (bundle_index, IndiceDeBusca.criar(bundle_index))
        _INDICES[id(bundle_index)] = guardado
    return guardado[1]


@dataclass
class ContextoDasFerramentas:
    """O que as ferramentas de uma pergunta podem ler. Um por pergunta: nada é compartilhado entre pessoas."""

    reconhecidos: tuple[str, ...]
    bundle_index: Mapping[str, str]
    chamadas: list[str] = field(default_factory=list)


def _registrar(ctx: ContextoDasFerramentas, nome: str, executar: Callable[[], tuple[str, int]]) -> str:
    ctx.chamadas.append(nome)
    inicio = time.perf_counter()
    try:
        resultado, itens = executar()
    except Exception:
        logger.warning("Ferramenta %s falhou em %.0f ms", nome, (time.perf_counter() - inicio) * 1000)
        return json.dumps({"erro": "ferramenta indisponível"})
    logger.info("Ferramenta %s: %d itens, %.0f ms", nome, itens, (time.perf_counter() - inicio) * 1000)
    return resultado


def criar_ferramentas(ctx: ContextoDasFerramentas) -> list[Function]:
    """As três ferramentas da lista fechada, presas ao contexto desta pergunta."""
    reconhecidos_nfc = frozenset(unicodedata.normalize("NFC", nome) for nome in ctx.reconhecidos)

    @tool(name="listar_sinais_reconhecidos")
    def listar_sinais_reconhecidos() -> str:
        """Lista os sinais que a câmera do Sinalume reconhece hoje (um de cada vez)."""

        def executar() -> tuple[str, int]:
            return json.dumps({"sinais": list(ctx.reconhecidos)}, ensure_ascii=False), len(ctx.reconhecidos)

        return _registrar(ctx, "listar_sinais_reconhecidos", executar)

    @tool(name="buscar_sinal_no_avatar")
    def buscar_sinal_no_avatar(termo: str) -> str:
        """Procura um sinal entre os sinais que o avatar (VLibras) sabe mostrar.

        Args:
            termo: a palavra procurada, em português, com até 40 caracteres (por exemplo, "casa").
        """

        def executar() -> tuple[str, int]:
            chave = chave_de_busca(termo)
            if chave is None:
                return json.dumps({"sinais": [], "motivo": "termo inválido"}, ensure_ascii=False), 0
            nomes = indice_de_busca(ctx.bundle_index).buscar(chave)
            sinais = [
                {"nome": nome, "reconhecido_pela_camera": unicodedata.normalize("NFC", nome) in reconhecidos_nfc}
                for nome in nomes
            ]
            return json.dumps({"sinais": sinais}, ensure_ascii=False), len(sinais)

        return _registrar(ctx, "buscar_sinal_no_avatar", executar)

    @tool(name="consultar_ajuda")
    def consultar_ajuda(tema: Tema) -> str:
        """Devolve o texto de ajuda do Sinalume sobre um tema.

        Args:
            tema: um de enquadramento, luz, um_sinal_por_vez, vocabulario, privacidade, limitacoes.
        """

        def executar() -> tuple[str, int]:
            textos = textos_de_ajuda()
            if tema not in textos:
                return json.dumps({"erro": "tema inválido"}, ensure_ascii=False), 0
            return json.dumps({"tema": tema, "texto": textos[tema]}, ensure_ascii=False), 1

        return _registrar(ctx, "consultar_ajuda", executar)

    return [listar_sinais_reconhecidos, buscar_sinal_no_avatar, consultar_ajuda]
