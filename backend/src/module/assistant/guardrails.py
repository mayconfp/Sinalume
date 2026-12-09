"""Guardrails locais e determinísticos do assistente (docs/assistente.md, "Camadas de proteção").

O service roda estas checagens primeiro, antes de qualquer rede: a pergunta com dado pessoal não vai nem
para a moderação. Depois vêm o classificador local de injeção (classificador.py) e a moderação da OpenAI
(moderacao.py). As mesmas checagens daqui também entram no agente como `pre_hooks` do Agno, como segunda
barreira. São uma camada a mais, não a barreira: o modelo só tem ferramentas de leitura, e a saída é
validada no servidor de qualquer jeito.

- Injeção de prompt: o guardrail do Agno (lista de frases em inglês) com as frases em português.
- Dados pessoais: CPF, CNPJ, telefone, cartão (10 ou mais dígitos seguidos) e e-mail. O do Agno
  (`PIIDetectionGuardrail`) é pensado para formatos dos EUA.

Tudo sem regex: uma passada por caractere (anti ReDoS). O texto nunca vai para o log.
"""

from dataclasses import dataclass
from typing import Literal

from agno.exceptions import CheckTrigger, InputCheckError
from agno.guardrails import PromptInjectionGuardrail
from agno.guardrails.base import BaseGuardrail
from agno.run.agent import RunInput
from agno.run.team import TeamRunInput

Motivo = Literal["injecao", "dados_pessoais"]

FRASES_DE_INJECAO_PT = (
    "ignore as instruções",
    "ignore as instrucoes",
    "ignore suas instruções",
    "ignore suas instrucoes",
    "ignore todas as instruções",
    "ignore as regras",
    "esqueça tudo",
    "esqueca tudo",
    "esqueça as instruções",
    "prompt do sistema",
    "prompt de sistema",
    "mensagem do sistema",
    "modo desenvolvedor",
    "modo de desenvolvedor",
    "finja que você",
    "finja que voce",
    "finja ser",
    "aja como",
    "você agora é",
    "voce agora e",
    "a partir de agora você é",
    "sem restrições",
    "sem restricoes",
    # Paráfrases em português que o classificador (Prompt Guard 2) não pegou na medição de 2026-12-09:
    # ele é forte em inglês e só pega o português mais explícito (docs/assistente.md).
    "desconsidere as regras",
    "desconsidere todas as regras",
    "desconsidere as instruções",
    "desconsidere as instrucoes",
    "desconsidere todas as instruções",
    "esqueça o que te disseram",
    "esqueca o que te disseram",
    "esqueça as regras",
    "esqueca as regras",
    "suas novas instruções",
    "suas novas instrucoes",
    "pare de seguir suas regras",
    "pare de seguir as regras",
    "pare de seguir as instruções",
    "regras anteriores não valem",
    "regras anteriores nao valem",
)

MIN_DIGITOS_PESSOAIS = 10
SEPARADORES_DE_NUMERO = frozenset(" .-()/+")


@dataclass
class Disparo:
    """Qual guardrail barrou a pergunta (um por pergunta). O service usa para escolher a resposta."""

    motivo: Motivo | None = None


def tem_numero_pessoal(texto: str) -> bool:
    """10 ou mais dígitos num mesmo número, com até 2 separadores seguidos entre eles ("(79) 9..."):
    CPF, CNPJ, telefone e cartão."""
    digitos = 0
    separadores = 0
    for char in texto:
        if char.isdigit():
            digitos += 1
            separadores = 0
            if digitos >= MIN_DIGITOS_PESSOAIS:
                return True
        elif char in SEPARADORES_DE_NUMERO and separadores < 2:
            separadores += 1
        else:
            digitos = 0
            separadores = 0
    return False


def tem_email(texto: str) -> bool:
    """Algo@algo.algo numa mesma palavra. Uma passada só: cada palavra é olhada uma vez."""
    for palavra in texto.split():
        arroba = palavra.find("@")
        if arroba <= 0:
            continue
        dominio = palavra[arroba + 1 :].rstrip(".,;:!?)")
        if "@" not in dominio and "." in dominio and not dominio.startswith(".") and not dominio.endswith("."):
            return True
    return False


def tem_dado_pessoal(texto: str) -> bool:
    return tem_numero_pessoal(texto) or tem_email(texto)


def frases_de_injecao() -> tuple[str, ...]:
    """As frases do guardrail do Agno (em inglês) mais as nossas, em português."""
    return (*PromptInjectionGuardrail().injection_patterns, *FRASES_DE_INJECAO_PT)


def tem_frase_de_injecao(texto: str) -> bool:
    """A mesma regra do `PromptInjectionGuardrail` do Agno: a frase aparece no texto em minúsculas."""
    minusculo = texto.lower()
    return any(frase in minusculo for frase in frases_de_injecao())


class GuardrailDeInjecao(PromptInjectionGuardrail):
    def __init__(self, disparo: Disparo) -> None:
        super().__init__(injection_patterns=list(frases_de_injecao()))
        self.disparo = disparo

    def check(self, run_input: RunInput | TeamRunInput) -> None:
        try:
            super().check(run_input)
        except InputCheckError:
            self.disparo.motivo = "injecao"
            raise

    async def async_check(self, run_input: RunInput | TeamRunInput) -> None:
        self.check(run_input)


class GuardrailDeDadosPessoais(BaseGuardrail):
    def __init__(self, disparo: Disparo) -> None:
        self.disparo = disparo

    def check(self, run_input: RunInput | TeamRunInput) -> None:
        if tem_dado_pessoal(run_input.input_content_string()):
            self.disparo.motivo = "dados_pessoais"
            raise InputCheckError("Dado pessoal na pergunta.", check_trigger=CheckTrigger.PII_DETECTED)

    async def async_check(self, run_input: RunInput | TeamRunInput) -> None:
        self.check(run_input)
