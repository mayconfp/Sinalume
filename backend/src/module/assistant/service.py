"""Assistente do guia de sinais, com Agno (docs/adr/011-assistente-com-agno.md).

Uma pergunta por vez, sem histórico. A ordem (docs/assistente.md, "Camadas de proteção"):
1. rate limit (usuário e IP) e teto diário de tokens próprio (separado do da tradução);
2. checagens locais e determinísticas: dados pessoais (400) e frases de injeção (fora do tema);
3. classificador local de injeção (Llama Prompt Guard 2), se ligado;
4. moderação da OpenAI (conteúdo nocivo); pedido de autolesão recebe a mensagem de apoio;
5. o agente, com as ferramentas da lista fechada, `tool_call_limit`, teto de pedidos ao modelo, timeout e as
   checagens do passo 2 de novo, como `pre_hooks` do Agno;
6. a saída é validada de novo aqui: texto simples, tamanho e cada sinal conferido no manifesto do VLibras.
   O selo "a câmera reconhece" vem da lista do modelo carregado, nunca do texto do modelo.

Os passos 3 e 4 rodam aqui, e não como `pre_hooks`: o Agno só repassa as exceções de guardrail; qualquer
outra (rede, modelo) ele registra e segue, o que seria falha aberta. Aqui, falha em qualquer camada barra a
pergunta. Qualquer falha vira uma mensagem fixa (503), nunca texto parcial do modelo. O log tem só o
resultado, os nomes das ferramentas, os pedidos, os tokens e o tempo: nunca a pergunta nem a resposta.
"""

import asyncio
import logging
import time
import unicodedata
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from agno.run import RunStatus

from src.core.config import Settings
from src.core.kv import KeyValueStore
from src.core.llm_budget import TokenBudget
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import service_unavailable_error, validation_error
from src.ml.executor import InferenceExecutor
from src.ml.registry import ModelRegistry
from src.module.assistant.agent import FORA_DO_TEMA, MotorDoAssistente, SaidaDoAgente
from src.module.assistant.guardrails import (
    Disparo,
    GuardrailDeDadosPessoais,
    GuardrailDeInjecao,
    tem_dado_pessoal,
    tem_frase_de_injecao,
)
from src.module.assistant.moderacao import ModeracaoIndisponivel, moderar
from src.module.assistant.schemas import MAX_RESPOSTA, MAX_SINAIS, RespostaOut, SinalMostrado
from src.module.assistant.tools import ContextoDasFerramentas, criar_ferramentas
from src.module.gloss.normalize import GLOSS_ALPHABET, MAX_TOKEN_CHARS
from src.module.signs.vocabulario import no_avatar, sinais_reconhecidos

logger = logging.getLogger("src.assistant")

DISABLED_DETAIL = "Assistente indisponível"
FAILED_DETAIL = "Não consegui responder agora. Tente de novo em instantes."
BUDGET_DETAIL = "Limite de perguntas de hoje atingido"
DADOS_PESSOAIS_DETAIL = "Não envie dados pessoais aqui (CPF, telefone, e-mail)."
# Para pedido de autolesão, em vez da recusa seca: o CVV atende de graça, 24 horas, pelo 188.
APOIO = (
    "Não consigo ajudar com isso aqui. Se você está passando por um momento difícil, o CVV atende de graça, "
    "a qualquer hora, pelo telefone 188."
)
# Tempo máximo do classificador local e da moderação (cada um), dentro do tempo total da pergunta.
TIMEOUT_DAS_CHECAGENS = 5.0

# Pior caso por pedido ao modelo, para o teto quando a resposta não traz `usage` ou a pergunta falha:
# instruções e ferramentas (~1.500) mais a saída máxima.
TOKENS_POR_PEDIDO_SEM_USAGE = 2_000

# Sinais de "texto que não é texto simples": a tela renderiza como texto de qualquer jeito, mas uma
# resposta com isso indica que o modelo saiu das regras, e ela não é usada.
_PROIBIDOS_NA_RESPOSTA = ("<", ">", "://", "www.", "](", "`")
_ALFABETO = frozenset(GLOSS_ALPHABET)


class RespostaInvalida(Exception):
    """A saída do modelo não passou na validação do servidor. `motivo` vai para o log (nunca o texto)."""

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


def validar_resposta(texto: object) -> str:
    if not isinstance(texto, str):
        raise RespostaInvalida("formato")
    texto = unicodedata.normalize("NFC", texto).strip()
    if not texto:
        raise RespostaInvalida("vazia")
    if len(texto) > MAX_RESPOSTA:
        raise RespostaInvalida("longa")
    if any(unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs") and char != "\n" for char in texto):
        raise RespostaInvalida("controle")
    minusculo = texto.lower()
    if any(proibido in minusculo for proibido in _PROIBIDOS_NA_RESPOSTA):
        raise RespostaInvalida("nao_e_texto_simples")
    return texto


def conferir_sinais(
    nomes: Iterable[object], reconhecidos: Iterable[str], bundle_index: Mapping[str, str]
) -> list[SinalMostrado]:
    """Cada nome pedido pelo modelo é conferido: precisa ser um sinal reconhecido ou existir no VLibras.
    O que não existe é descartado (nunca chega ao avatar)."""
    reconhecidos_nfc = {unicodedata.normalize("NFC", nome): nome for nome in reconhecidos}
    # Só a forma de um sinal só (AMOR → AMOR); BOM de BOM-DIA não é "reconhecido" sozinho.
    exatos_reconhecidos = set()
    for nome in reconhecidos_nfc.values():
        avatar_do_sinal = no_avatar(nome, bundle_index)
        if avatar_do_sinal is not None and len(avatar_do_sinal) == 1:
            exatos_reconhecidos.add(avatar_do_sinal[0])
    sinais: list[SinalMostrado] = []
    vistos: set[str] = set()
    for nome in list(nomes)[: MAX_SINAIS * 2]:
        if not isinstance(nome, str):
            continue
        nfc = unicodedata.normalize("NFC", nome).strip()
        if not nfc or len(nfc) > MAX_TOKEN_CHARS or any(char not in _ALFABETO for char in nfc) or nfc in vistos:
            continue
        if nfc in reconhecidos_nfc:
            avatar = no_avatar(reconhecidos_nfc[nfc], bundle_index)
            reconhecido = True
        elif nfc in bundle_index:
            avatar = (bundle_index[nfc],)
            # Um nome do VLibras que é a forma no avatar de um sinal reconhecido (ex.: AMOR).
            reconhecido = avatar[0] in exatos_reconhecidos
        else:
            continue
        if avatar is None:
            continue
        vistos.add(nfc)
        sinais.append(SinalMostrado(nome=nfc, avatar=list(avatar), reconhecido=reconhecido))
        if len(sinais) == MAX_SINAIS:
            break
    return sinais


@dataclass
class AssistantService:
    settings: Settings
    motor: MotorDoAssistente | None
    models: ModelRegistry | None
    kv: KeyValueStore
    limiter: RateLimiter
    executor: InferenceExecutor
    ip: str

    async def perguntar(self, pergunta: str, user_id: uuid.UUID) -> RespostaOut:
        await enforce_route_limit(
            self.limiter, self.settings.ASSISTANT_RATE_LIMIT, [f"assistant:user:{user_id}", f"assistant:ip:{self.ip}"]
        )
        if self.motor is None or self.models is None or self.models.signs is None:
            raise service_unavailable_error(DISABLED_DETAIL)
        prompt_guard = self.models.prompt_guard
        if self.settings.ASSISTANT_PROMPT_GUARD_ENABLED and prompt_guard is None:
            # Ligado na configuração, mas não carregado: nunca roda sem ele.
            raise service_unavailable_error(DISABLED_DETAIL)

        budget = TokenBudget(
            self.kv,
            "assistant:tokens",
            self.settings.ASSISTANT_USER_DAILY_TOKENS,
            self.settings.ASSISTANT_GLOBAL_DAILY_TOKENS,
            BUDGET_DETAIL,
        )
        now = datetime.now(UTC)
        keys = budget.keys(str(user_id), now)
        await budget.check(keys, now)

        barrada = await self._checar_entrada(pergunta, prompt_guard)
        if barrada is not None:
            return barrada

        reconhecidos = sinais_reconhecidos(self.models.signs)
        contexto = ContextoDasFerramentas(reconhecidos=reconhecidos, bundle_index=self.models.bundle_index)
        disparo = Disparo()
        http, transporte = self.motor.cliente_http()
        agente = self.motor.criar_agente(
            criar_ferramentas(contexto), [GuardrailDeInjecao(disparo), GuardrailDeDadosPessoais(disparo)], http
        )
        inicio = time.perf_counter()
        resultado = "ok"
        tokens = 0
        try:
            try:
                saida = await asyncio.wait_for(agente.arun(pergunta), self.settings.ASSISTANT_TIMEOUT_SECONDS)
            except TimeoutError:
                resultado = "timeout"
                raise service_unavailable_error(FAILED_DETAIL) from None
            except Exception:
                # O Agno devolve status=error na maioria das falhas; o resto também não pode vazar.
                resultado = "erro_do_agente"
                raise service_unavailable_error(FAILED_DETAIL) from None
            tokens = _tokens_da_execucao(saida, transporte.pedidos)

            if disparo.motivo == "dados_pessoais":
                resultado = "guardrail_dados_pessoais"
                raise validation_error(DADOS_PESSOAIS_DETAIL)
            if disparo.motivo == "injecao":
                resultado = "guardrail_injecao"
                return RespostaOut(resposta=FORA_DO_TEMA, sinais=[])
            if saida.status != RunStatus.completed or not isinstance(saida.content, SaidaDoAgente):
                resultado = "falha_do_modelo" if saida.status != RunStatus.completed else "fora_do_schema"
                raise service_unavailable_error(FAILED_DETAIL)
            try:
                resposta = validar_resposta(saida.content.resposta)
            except RespostaInvalida as exc:
                resultado = f"resposta_{exc.motivo}"
                raise service_unavailable_error(FAILED_DETAIL) from None
            sinais = conferir_sinais(saida.content.sinais, reconhecidos, self.models.bundle_index)
            return RespostaOut(resposta=resposta, sinais=sinais)
        finally:
            if resultado not in ("ok", "guardrail_injecao", "guardrail_dados_pessoais"):
                # Na falha, o pior caso: cada pedido feito ao modelo pode ter gastado o máximo.
                tokens = max(tokens, transporte.pedidos * (TOKENS_POR_PEDIDO_SEM_USAGE + self.motor.max_tokens))
            await budget.charge(keys, tokens)
            await http.aclose()
            logger.info(
                "Assistente: %s, ferramentas %s, %d pedidos ao modelo, %d tokens, %.0f ms",
                resultado,
                ",".join(contexto.chamadas) or "-",
                transporte.pedidos,
                tokens,
                (time.perf_counter() - inicio) * 1000,
            )


    async def _checar_entrada(self, pergunta: str, prompt_guard: object) -> RespostaOut | None:
        """Camadas antes do agente, da mais barata à que usa a rede. Devolve a resposta fixa quando uma
        barra a pergunta, levanta o erro quando ela é recusada ou uma camada falha, ou None para seguir."""
        if self.motor is None:
            raise service_unavailable_error(DISABLED_DETAIL)
        inicio = time.perf_counter()
        resultado = None
        try:
            if tem_dado_pessoal(pergunta):
                resultado = "guardrail_dados_pessoais"
                raise validation_error(DADOS_PESSOAIS_DETAIL)
            if tem_frase_de_injecao(pergunta):
                resultado = "guardrail_injecao"
                return RespostaOut(resposta=FORA_DO_TEMA, sinais=[])

            if prompt_guard is not None:
                try:
                    probabilidade = await self.executor.run(
                        prompt_guard.probabilidade,  # type: ignore[attr-defined]
                        pergunta,
                        timeout=TIMEOUT_DAS_CHECAGENS,
                    )
                except Exception:
                    resultado = "classificador_indisponivel"
                    raise service_unavailable_error(FAILED_DETAIL) from None
                if probabilidade >= self.settings.ASSISTANT_PROMPT_GUARD_THRESHOLD:
                    resultado = "guardrail_classificador"
                    return RespostaOut(resposta=FORA_DO_TEMA, sinais=[])

            try:
                moderacao = await asyncio.wait_for(moderar(self.motor, pergunta), TIMEOUT_DAS_CHECAGENS)
            except (ModeracaoIndisponivel, TimeoutError) as exc:
                motivo = exc.motivo if isinstance(exc, ModeracaoIndisponivel) else "timeout"
                resultado = f"moderacao_indisponivel_{motivo}"
                raise service_unavailable_error(FAILED_DETAIL) from None
            if moderacao.autolesao:
                resultado = "guardrail_moderacao_apoio"
                return RespostaOut(resposta=APOIO, sinais=[])
            if moderacao.sinalizada:
                resultado = "guardrail_moderacao"
                return RespostaOut(resposta=FORA_DO_TEMA, sinais=[])
            return None
        finally:
            if resultado is not None:
                # Barrada antes do agente: nada de tokens gastos (a moderação é gratuita).
                logger.info(
                    "Assistente: %s, ferramentas %s, %d pedidos ao modelo, %d tokens, %.0f ms",
                    resultado,
                    "-",
                    0,
                    0,
                    (time.perf_counter() - inicio) * 1000,
                )


def _tokens_da_execucao(saida: object, pedidos: int) -> int:
    metricas = getattr(saida, "metrics", None)
    total = getattr(metricas, "total_tokens", None)
    if isinstance(total, int) and not isinstance(total, bool) and total > 0:
        return total
    # Sem `usage` confiável, o pior caso: o teto nunca fica para trás.
    return pedidos * TOKENS_POR_PEDIDO_SEM_USAGE
