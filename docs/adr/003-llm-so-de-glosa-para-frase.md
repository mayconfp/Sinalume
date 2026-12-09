# 003. LLM só de glosa para frase, fora do laço de tempo real

**Status:** aceita (2026-11-18), implementada em 2026-12-04.

## Contexto
- O classificador devolve sinais soltos ("EU IR MERCADO AMANHÃ"), e a pessoa ouvinte precisa de uma frase
  em português.
- Um LLM genérico não substitui o classificador: viu pouco vídeo de Libras, e chamar um modelo grande a
  cada poucos quadros é caro e lento.
- Fala e sinais podem conter prompt injection.

## Opções
1. LLM no laço de tempo real (multimodal sobre a câmera).
2. Agente com ferramentas decidindo o que fazer.
3. **Uma chamada de entrada e saída fixas:** entra a glosa validada, sai uma frase validada.

## Decisão
Opção 3, com estas garantias:
- **Entrada:**
  - só glosa, com cada token conferido contra o alfabeto de glosa;
  - prompt de sistema fixo no código e separado da glosa, que vai como JSON;
  - cliente HTTP próprio, com URL fixa e sem SDK.
- **Saída:**
  - `json_schema` estrito e Pydantic com `extra="forbid"`;
  - sem campo de confiança, porque a autoavaliação do modelo veio "alta" em todas as frases, inclusive as
    ambíguas.
- **Limites:** timeout, teto de tokens por resposta e tetos diários por usuário e global.
- **Falha fechada:** em qualquer falha, a tela mostra a glosa, nunca uma frase inventada.

## Medidas (rodadas exploratórias)
- 19 de 20 frases fiéis na primeira rodada.
- Instruções escondidas na glosa foram traduzidas, nunca obedecidas (teste pequeno, sem prova de
  resistência a ataques elaborados).
- O erro principal foi acrescentar tempo verbal ausente na glosa; o prompt passou a exigir o presente
  sem marcador.
- Mais raciocínio e modelos maiores não melhoraram a tarefa.

## Consequências
- O LLM nunca vê texto livre, imagem, áudio, IDs internos ou dados de outros usuários.
- A tradução depende de um provedor externo: é transferência internacional de dados (LGPD, art. 33).
- O conjunto de avaliação versionado ([backend/eval/glosa-frase.md](../../backend/eval/glosa-frase.md))
  roda a cada troca de modelo ou de prompt. As frases esperadas ainda precisam de revisão por pessoa
  fluente.

Detalhes: [ai-and-translation.md](../ai-and-translation.md).
