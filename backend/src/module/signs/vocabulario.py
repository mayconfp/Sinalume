"""Os sinais que a câmera reconhece e como o avatar mostra cada um (guia "Sinais que eu reconheço").

O nome do sinal vem do modelo carregado (`signs.json`); o nome no avatar vem do manifesto versionado dos
23.397 sinais do VLibras (`ModelRegistry.bundle_index`). Dois sinais do vocabulário não existem com o
mesmo nome no VLibras e têm um mapa fixo. Sinal sem forma no avatar fica com `avatar=None`, e a tela
mostra o motivo em vez do botão.
"""

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Nome no vocabulário → glosa que o avatar sinaliza (docs/machine-learning.md).
AVATAR_ESPECIAIS: Mapping[str, tuple[str, ...]] = {
    "BOM-DIA": ("BOM", "DIA"),
    # Sem sinal próprio no VLibras: datilologia.
    "IA": ("I", "A"),
}


@dataclass(frozen=True)
class SinalDoVocabulario:
    nome: str
    avatar: tuple[str, ...] | None


def no_avatar(nome: str, bundle_index: Mapping[str, str]) -> tuple[str, ...] | None:
    """A glosa que o avatar sinaliza para `nome`, com os nomes exatos do manifesto; None se não houver."""
    tokens = AVATAR_ESPECIAIS.get(nome, (nome,))
    exatos = tuple(bundle_index.get(unicodedata.normalize("NFC", token)) for token in tokens)
    if any(exato is None for exato in exatos):
        return None
    return tuple(exato for exato in exatos if exato is not None)


def sinais_reconhecidos(modelo: Any) -> tuple[str, ...]:
    """Os nomes do modelo carregado, na ordem do `signs.json`, sem o "nenhum sinal"."""
    return tuple(nome for nome in modelo.classes if nome != modelo.nenhum)


def vocabulario(modelo: Any, bundle_index: Mapping[str, str]) -> tuple[SinalDoVocabulario, ...]:
    return tuple(SinalDoVocabulario(nome, no_avatar(nome, bundle_index)) for nome in sinais_reconhecidos(modelo))
