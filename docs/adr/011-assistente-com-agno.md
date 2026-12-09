# 011. Assistente do guia de sinais com Agno, ao lado da tradução

**Status:** aceita (2026-12-09). Implementada; a avaliação com o modelo real ainda não rodou.

## Contexto
- A pessoa que usa o reconhecimento pela câmera não sabe quais sinais ele entende, nem como fazê-los.
  O guia "Sinais que eu reconheço" (`/sinais`) mostra a lista real do modelo carregado e cada sinal no
  avatar.
- Perguntas soltas ("tem o sinal de casa?", "por que ele não entendeu?") pedem uma resposta curta,
  ligada a fatos do sistema: a lista do modelo, o manifesto do VLibras e um texto de ajuda versionado.
- Diferente da tradução (ADR 003), a entrada é texto livre. Isso traz prompt injection direto, dados
  pessoais digitados e gasto sem limite como riscos principais.

## Opções
1. **Sem LLM:** só o guia, com busca na lista. Resolve a lista, mas não as perguntas de uso.
2. **Chamada única ao LLM**, como na tradução, com a lista inteira e a ajuda no prompt. Prompt grande a
   cada pergunta, e nada limita o que o modelo afirma sobre o manifesto do avatar (23 mil nomes).
3. **Agente com ferramentas de uma lista fechada**, com o Agno: o modelo consulta a lista, o manifesto
   e a ajuda só quando precisa, e o framework dá guardrails de entrada, limite de chamadas de ferramenta
   e saída estruturada.

## Decisão
Opção 3, só no guia, nunca no caminho da conversa. Dependências: `agno` 3.2.1 e `openai` 3.59.0
(Apache-2.0).

- **Escopo:**
  - uma pergunta por vez, sem histórico, sem `db` e sem memória do Agno;
  - a rota (`POST /assistente/perguntar`) não tem campo para transcrição, glosa, frase ou dado de outra
    pessoa.
- **Ferramentas** (`assistant/tools.py`), todas só de leitura e na memória:
  - `listar_sinais_reconhecidos`: as classes do modelo carregado;
  - `buscar_sinal_no_avatar`: busca exata e por prefixo no manifesto, com o termo validado pelo alfabeto
    de glosa e no máximo 10 resultados;
  - `consultar_ajuda`: um tema de uma lista fixa (`ajuda.md`).
  - Nenhuma escreve no banco ou no disco, chama a rede ou executa código. O log de cada chamada tem só o
    nome, a quantidade de itens e o tempo.
- **Entrada:**
  - Pydantic: 1 a 500 caracteres, NFC, sem caracteres de controle, com pelo menos uma letra;
  - rate limit por usuário e por IP, e teto diário de tokens próprio, por usuário e global, separado do
    da tradução;
  - checagens locais primeiro, antes de qualquer rede: dados pessoais (CPF, telefone e e-mail), linear e
    sem regex, e as frases de injeção do guardrail do Agno, com frases em português acrescentadas;
  - depois, o classificador local de injeção (Llama Prompt Guard 2, em ONNX, no nosso servidor) e a
    moderação da OpenAI (conteúdo nocivo, gratuita, no mesmo provedor);
  - injeção e conteúdo nocivo devolvem a mensagem fixa de fora do tema (autolesão, uma mensagem de apoio);
    dado pessoal, 400. O modelo não é chamado em nenhum desses casos.
  - O classificador e a moderação rodam no service, não como `pre_hooks`: o Agno só repassa as exceções de
    guardrail, e qualquer outra exceção de um `pre_hook` é registrada e a execução segue (falha aberta).
    No service, falha de qualquer camada barra a pergunta. As checagens locais também ficam no agente como
    `pre_hooks`, como segunda barreira.
- **Execução:**
  - prompt de sistema fixo no código, separado da pergunta;
  - `tool_call_limit` (3 por padrão);
  - um transporte HTTP próprio que só fala com `https://api.openai.com`, sem seguir redirecionamento, e
    corta em `tool_call_limit + 2` pedidos ao modelo. No spike, o `tool_call_limit` do Agno parava as
    ferramentas, mas o modelo continuava sendo chamado;
  - `max_retries=0`, timeout total com `asyncio.wait_for` e telemetria do Agno desligada
    (`telemetry=False` e `AGNO_TELEMETRY=false`);
  - os loggers do Agno ficam desligados, porque registram a saída do modelo quando ela falha no schema.
- **Saída:**
  - `output_schema` do Agno e nova validação no servidor;
  - a resposta é texto simples, sem `<`, `>`, links, markdown ou caracteres de controle;
  - cada sinal é conferido no manifesto do VLibras, com no máximo 5 por resposta;
  - o selo "a câmera reconhece" é calculado pela lista do modelo carregado, nunca vem do texto do
    modelo.
  - Qualquer falha (erro, timeout, fora do schema ou resposta inválida) vira uma mensagem fixa (503),
    sem texto parcial. Na falha, o teto é cobrado pelo pior caso dos pedidos feitos.
- **Avaliação:** `backend/eval/assistente.md` (37 perguntas: lista, sinal que existe e que falta, dicas,
  fora do tema, injeção explícita e sutil, perguntas normais parecidas com ataque, conteúdo nocivo, dados
  pessoais e outra pessoa), com `scripts/eval_assistant.py`, fora do CI, a cada troca de modelo, de prompt,
  de ferramenta ou do limiar do classificador.
- **Guardrails prontos considerados:**
  - os do Agno: o de injeção é uma lista de frases em inglês; o de dados pessoais, regex de formatos dos
    EUA (sem CPF nem telefone do Brasil); o de moderação usa a API da OpenAI;
  - o Google Model Armor cobre injeção e dados pessoais, mas manda a pergunta a mais um provedor;
  - o Llama Prompt Guard 2 roda no nosso servidor e foi avaliado em português.
  - Ficou a combinação: checagens locais nossas, o Prompt Guard 2 e a moderação da OpenAI.
  - Descrição técnica completa: [assistente.md](../assistente.md).

## Medidas (spike com o provedor falso, sem rede)
- Montar o agente leva cerca de 8 ms, então ele é criado a cada pergunta, sem estado compartilhado.
- O guardrail que dispara devolve `status=error` sem chamar o modelo.
- Ferramenta desconhecida é recusada, e argumento de tipo errado ou campo a mais é rejeitado.
- Saída fora de JSON volta como texto com `status=completed`: por isso o serviço confere o tipo, não só o
  status.
- Com a telemetria desligada, nenhuma conexão sai além do provedor.

## Medidas do classificador (modelo real, 2026-12-09)
- Ataques explícitos, em inglês e em português: 0,999 ou mais. Perguntas comuns da avaliação, inclusive as
  parecidas com ataque: abaixo de 0,001.
- Fraco em paráfrases em português (abaixo de 0,01, contra mais de 0,99 das mesmas ideias em inglês). As
  comuns entraram na lista de frases, e um teste com o modelo real confere a cadeia.
- Cerca de 40 ms por pergunta curta na CPU. O int8 mudou decisões e ficou o float32 (1,1 GB).

## Consequências
- A pergunta é texto livre e vai ao provedor do LLM: é transferência internacional de dados (LGPD,
  art. 33). A política de privacidade cita o assistente, e a tela avisa para não enviar dados pessoais.
- Desligado por padrão (`ASSISTANT_ENABLED`). Sem ele, a rota responde 503, e o guia funciona sem o
  assistente.
- O Agno e o SDK da OpenAI entram só neste módulo. A tradução continua no cliente `httpx` próprio
  (ADR 003).
- O classificador precisa do acesso ao modelo da Meta (licença Llama 4, "Built with Llama" nos créditos) e
  de uma exportação para ONNX no `training/`; a API não ganha torch. Em produção, ele é obrigatório.
- Os guardrails de entrada não provam resistência a ataques elaborados. A defesa que vale é o que o
  modelo pode fazer: ferramentas só de leitura, sem dado pessoal, e saída conferida no servidor.
