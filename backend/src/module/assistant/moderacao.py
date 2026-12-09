"""Moderação de conteúdo da pergunta, pela API de moderação da OpenAI (docs/assistente.md).

- Gratuita, no mesmo provedor que já recebe a pergunta: não abre transferência de dados nova.
- Roda no service, depois das checagens locais (a pergunta com dado pessoal nunca chega aqui) e antes do
  agente. Fora dos `pre_hooks` do Agno de propósito: lá, uma exceção que não seja de guardrail só vai para
  o log e a execução segue (falha aberta). Aqui, qualquer falha barra a pergunta (falha fechada).
- O mesmo cliente HTTP do agente: host fixo, sem redirecionamento, timeout e um pedido só.
- A resposta é validada por um schema estrito; o que não bater vira falha.
- Pega conteúdo nocivo (ódio, violência, autolesão...). Não é detector de injeção: isso é o
  classificador local (classificador.py).
"""

from typing import TYPE_CHECKING

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

if TYPE_CHECKING:
    from src.module.assistant.agent import MotorDoAssistente

MODELO_DE_MODERACAO = "omni-moderation-latest"
_PREFIXO_AUTOLESAO = "self-harm"


class ModeracaoIndisponivel(Exception):
    """A moderação não respondeu, ou respondeu fora do formato. `motivo` vai para o log (nunca o texto)."""

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


class _Resultado(BaseModel):
    model_config = ConfigDict(extra="ignore")

    flagged: bool
    categories: dict[str, bool | None]


class _Resposta(BaseModel):
    model_config = ConfigDict(extra="ignore")

    results: list[_Resultado] = Field(min_length=1, max_length=1)


class ResultadoDaModeracao(BaseModel):
    sinalizada: bool
    autolesao: bool


def ler_resposta(corpo: object) -> ResultadoDaModeracao:
    try:
        resultado = _Resposta.model_validate(corpo).results[0]
    except ValidationError:
        raise ModeracaoIndisponivel("formato") from None
    autolesao = any(valor is True for nome, valor in resultado.categories.items() if nome.startswith(_PREFIXO_AUTOLESAO))
    return ResultadoDaModeracao(sinalizada=resultado.flagged or autolesao, autolesao=autolesao)


async def moderar(motor: "MotorDoAssistente", texto: str) -> ResultadoDaModeracao:
    from src.module.assistant.agent import OPENAI_BASE_URL

    http, _ = motor.cliente_http(max_pedidos=1)
    try:
        resposta = await http.post(
            f"{OPENAI_BASE_URL}/moderations",
            json={"model": MODELO_DE_MODERACAO, "input": texto},
            headers={"Authorization": f"Bearer {motor.api_key}"},
        )
        if resposta.status_code != 200:
            raise ModeracaoIndisponivel(f"http_{resposta.status_code}")
        try:
            corpo = resposta.json()
        except ValueError:
            raise ModeracaoIndisponivel("json") from None
    except httpx.HTTPError:
        raise ModeracaoIndisponivel("rede") from None
    finally:
        await http.aclose()
    return ler_resposta(corpo)
