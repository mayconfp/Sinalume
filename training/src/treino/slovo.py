"""Slovo (língua de sinais russa), só para o pré-treino da variante 4 de docs/machine-learning.md.

Licença própria, derivada da CC BY-SA 4.0 e que não é Creative Commons ("Public license with attribution
and conditions reserved"): tem atribuição e "compartilhar igual", e não cede o direito de imagem das
pessoas filmadas. Os pesos pré-treinados no Slovo nunca são combinados com fonte NC e não são publicados
sem a análise da licença (fontes.AVISO_SLOVO).

O `annotations.tsv` do zip tem `attachment_id, text, user_id, height, width, length, train, begin, end`.
A divisão `train` do Slovo NÃO separa pessoas (92 dos 194 sinalizadores estão nos dois lados), então a
validação do pré-treino é sorteada aqui, por pessoa.
"""

from __future__ import annotations

import csv
import io
import random
import zipfile
from dataclasses import dataclass
from pathlib import Path

from treino.rotulos import Amostra

SLOVO_ZIP = "slovo_full360.zip"
ANOTACOES = "annotations.tsv"
SEM_SINAL = "no_event"
"""Linhas de "nenhum sinal" do Slovo: trechos de outros vídeos, sem arquivo próprio. Ficam de fora."""
SEMENTE_DIVISAO = 2026
FRACAO_VALIDACAO = 0.15
"""Fração aproximada dos vídeos na validação do pré-treino, sorteada por pessoa."""
ANOTACOES_MAX_BYTES = 50 * 1024**2


@dataclass(frozen=True)
class Linha:
    attachment_id: str
    texto: str
    user_id: str
    treino_slovo: bool


def ler_anotacoes(zip_path: Path) -> list[Linha]:
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(ANOTACOES)
        if info.file_size > ANOTACOES_MAX_BYTES:
            raise ValueError("annotations.tsv grande demais")
        texto = zf.read(info).decode("utf-8")
    return parse_anotacoes(texto)


def parse_anotacoes(texto: str) -> list[Linha]:
    out = []
    for r in csv.DictReader(io.StringIO(texto), delimiter="\t"):
        aid, user = r["attachment_id"].strip(), r["user_id"].strip()
        if not aid or not user or not all(c.isalnum() or c == "-" for c in aid + user):
            raise ValueError(f"linha com identificador fora do padrão: {aid!r}")
        out.append(Linha(aid, r["text"].strip(), user, r["train"].strip() == "True"))
    return out


def membro(linha: Linha) -> str:
    return f"{'train' if linha.treino_slovo else 'test'}/{linha.attachment_id}.mp4"


def sinalizador(user_id: str) -> str:
    return f"slovo-{user_id[:12]}"


def amostra(linha: Linha) -> Amostra:
    return Amostra("slovo", linha.texto, sinalizador(linha.user_id), linha.attachment_id)


def sinais(linhas: list[Linha]) -> list[Linha]:
    """Só as linhas de sinal (sem o `no_event`)."""
    return [x for x in linhas if x.texto != SEM_SINAL]


def piloto(linhas: list[Linha], n: int) -> list[Linha]:
    """`n` vídeos sorteados com random.Random(2026), fixo antes da passada (docs/machine-learning.md)."""
    todas = sorted(sinais(linhas), key=lambda x: x.attachment_id)
    return random.Random(SEMENTE_DIVISAO).sample(todas, min(n, len(todas)))


def validacao_por_pessoa(linhas: list[Linha], fracao: float = FRACAO_VALIDACAO) -> set[str]:
    """Sinalizadores (ids do `sinalizador()`) da validação do pré-treino: pessoas sorteadas com
    random.Random(2026), em ordem, até somar `fracao` dos vídeos de sinal. Quem está na validação nunca
    está no treino."""
    contagem: dict[str, int] = {}
    for x in sinais(linhas):
        s = sinalizador(x.user_id)
        contagem[s] = contagem.get(s, 0) + 1
    pessoas = sorted(contagem)
    random.Random(SEMENTE_DIVISAO).shuffle(pessoas)
    alvo, soma, out = fracao * sum(contagem.values()), 0, set()
    for p in pessoas:
        if soma >= alvo:
            break
        if soma + contagem[p] > 2 * alvo:  # uma pessoa enorme sozinha não vira a validação inteira
            continue
        out.add(p)
        soma += contagem[p]
    return out
