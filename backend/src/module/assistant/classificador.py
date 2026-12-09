"""Classificador local de prompt injection: Llama Prompt Guard 2 (86M), em ONNX (docs/assistente.md).

- Roda no nosso servidor, na CPU, pelo onnxruntime: a pergunta não vai a mais nenhum provedor.
- Carregado uma vez no lifespan (src/ml/registry.py), com o SHA-256 de cada arquivo conferido. Faltando
  arquivo, formato inesperado ou checksum diferente, a API não sobe (falha fechada).
- Duas classes, benigno e malicioso; devolve a probabilidade de malicioso. O limiar fica na configuração
  (`ASSISTANT_PROMPT_GUARD_THRESHOLD`) e é calibrado pelo conjunto de avaliação.
- O modelo lê até 512 tokens: texto maior é cortado em janelas sobrepostas, e vale a maior probabilidade
  (recomendação do cartão do modelo). A pergunta tem até 500 caracteres, então quase sempre é uma janela.
- Não substitui as outras camadas: ataques feitos para enganar o classificador existem (cartão do modelo,
  "adaptive attacks"). O que limita o dano é o agente só ter ferramentas de leitura.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

MAX_TOKENS = 512
SOBREPOSICAO = 64
MAX_JANELAS = 4
ARQUIVO_DO_MODELO = "model.onnx"
ARQUIVO_DO_TOKENIZADOR = "tokenizer.json"
ARQUIVO_DE_CONFIGURACAO = "config.json"
ROTULO_MALICIOSO = "MALICIOUS"
_ENTRADAS = ("input_ids", "attention_mask")


class ClassificadorInvalido(Exception):
    pass


class _Sessao(Protocol):
    def run(self, output_names: Any, input_feed: dict[str, Any]) -> list[Any]: ...


@dataclass(frozen=True)
class ClassificadorDeInjecao:
    sessao: _Sessao
    tokenizador: Any
    indice_malicioso: int
    entradas: tuple[str, ...]

    def probabilidade(self, texto: str) -> float:
        """Probabilidade de malicioso, a maior entre as janelas do texto."""
        codificado = self.tokenizador.encode(texto)
        janelas = [codificado, *codificado.overflowing][:MAX_JANELAS]
        maior = 0.0
        for janela in janelas:
            ids = np.asarray([janela.ids], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": np.asarray([janela.attention_mask], dtype=np.int64)}
            if "token_type_ids" in self.entradas:
                feed["token_type_ids"] = np.zeros_like(ids)
            logits = np.asarray(self.sessao.run(None, feed)[0], dtype=np.float64)
            if logits.shape != (1, 2) or not np.all(np.isfinite(logits)):
                raise ClassificadorInvalido("saída fora do formato")
            exp = np.exp(logits[0] - logits[0].max())
            maior = max(maior, float(exp[self.indice_malicioso] / exp.sum()))
        return maior


def indice_do_rotulo_malicioso(config: object) -> int:
    rotulos = config.get("id2label") if isinstance(config, dict) else None
    if not isinstance(rotulos, dict) or len(rotulos) != 2:
        raise ClassificadorInvalido("config.json sem os dois rótulos")
    for chave, rotulo in rotulos.items():
        if isinstance(rotulo, str) and rotulo.upper() == ROTULO_MALICIOSO and str(chave) in ("0", "1"):
            return int(chave)
    raise ClassificadorInvalido("config.json sem o rótulo de malicioso")


def carregar(model_dir: Path) -> ClassificadorDeInjecao:
    """Chamado pelo registry depois de conferir os checksums da pasta."""
    import onnxruntime as ort
    from tokenizers import Tokenizer

    try:
        config = json.loads((model_dir / ARQUIVO_DE_CONFIGURACAO).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ClassificadorInvalido("config.json ilegível") from exc
    indice = indice_do_rotulo_malicioso(config)

    tokenizador = Tokenizer.from_file(str(model_dir / ARQUIVO_DO_TOKENIZADOR))
    tokenizador.enable_truncation(max_length=MAX_TOKENS, stride=SOBREPOSICAO)
    tokenizador.no_padding()

    opcoes = ort.SessionOptions()
    opcoes.intra_op_num_threads = 2
    opcoes.inter_op_num_threads = 1
    opcoes.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sessao = ort.InferenceSession(
        str(model_dir / ARQUIVO_DO_MODELO), sess_options=opcoes, providers=["CPUExecutionProvider"]
    )
    entradas = tuple(entrada.name for entrada in sessao.get_inputs())
    if any(nome not in entradas for nome in _ENTRADAS) or not set(entradas) <= {*_ENTRADAS, "token_type_ids"}:
        raise ClassificadorInvalido("entradas do ONNX inesperadas")
    classificador = ClassificadorDeInjecao(
        sessao=sessao, tokenizador=tokenizador, indice_malicioso=indice, entradas=entradas
    )
    # Uma classificação de aquecimento: o formato da saída é conferido já no startup.
    classificador.probabilidade("Quais sinais a câmera reconhece?")
    return classificador
