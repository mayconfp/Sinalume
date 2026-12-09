# Assistente do guia de sinais: agente, tool calling e guardrails

Como funciona o único agente de IA do Sinalume: o que ele faz, como chama ferramentas, quais camadas de
proteção rodam antes e depois do modelo, e por que cada uma está onde está. A decisão de usar um agente
(e o Agno) está em [adr/011](adr/011-assistente-com-agno.md); o resto da camada de IA (transcrição, glosa,
frase e voz), em [ai-and-translation.md](ai-and-translation.md).

Código: `backend/src/module/assistant/`. Testes: `backend/tests/test_assistant_flow.py`.

## O que ele faz

Fica na tela "Sinais que eu reconheço" (`/sinais`), ao lado da lista de sinais. A pessoa escreve uma
pergunta curta, e o assistente responde em até 3 frases e mostra os sinais no avatar.

| Pergunta | O que acontece |
| --- | --- |
| "Quais sinais a câmera reconhece?" | consulta a lista do modelo carregado e responde |
| "Como faço o sinal de amor?" | confere o sinal e mostra AMOR no avatar, com o selo "a câmera reconhece" |
| "Tem o sinal de casa?" | busca no manifesto do VLibras: o avatar tem, a câmera não reconhece |
| "Por que ele não entendeu meu sinal?" | consulta o texto de ajuda (luz, enquadramento, um sinal por vez) |
| "Qual a capital da França?" | responde com a mensagem fixa de fora do tema |

**O que ele não faz, de propósito:**
- não participa da tradução: fala → Libras e sinais → frase continuam um pipeline fixo, sem agente
  ([adr/003](adr/003-llm-so-de-glosa-para-frase.md));
- não recebe a conversa: a rota só tem o campo `pergunta`, sem transcrição, glosa, frase ou dado de outra
  pessoa;
- não lembra nada: cada pergunta cria um agente novo, sem histórico, banco ou memória;
- não escreve nada: nenhuma ferramenta grava em banco ou disco, chama a rede ou executa código.

Vem desligado (`ASSISTANT_ENABLED=false`); sem ele, o guia funciona normalmente e a rota responde 503.

## Como um agente com tool calling funciona aqui

Num agente, o modelo não responde de memória: ele recebe a lista de ferramentas (nome, descrição e o
schema JSON dos argumentos) e decide se precisa de alguma. Quando precisa, devolve um pedido de chamada
(`tool_calls`) em vez de texto. O servidor executa a ferramenta e devolve o resultado ao modelo, que então
responde ou pede outra. O Agno faz esse laço; o servidor controla o que cada passo pode fazer.

```mermaid
sequenceDiagram
    participant F as Front (/sinais)
    participant S as AssistantService
    participant A as Agente (Agno)
    participant M as Modelo (OpenAI)
    participant T as Ferramentas (só leitura)
    F->>S: POST /assistente/perguntar {pergunta}
    S->>S: camadas 1 a 4 (abaixo)
    S->>A: agente novo, sem histórico
    A->>M: instruções + pergunta + schemas das ferramentas
    M-->>A: tool_call buscar_sinal_no_avatar {"termo": "casa"}
    A->>T: argumentos validados pelo schema
    T-->>A: JSON com os nomes exatos encontrados
    A->>M: resultado da ferramenta (como dado)
    M-->>A: saída estruturada {resposta, sinais}
    A-->>S: RunOutput
    S->>S: camada 6: validação da saída
    S-->>F: {resposta, sinais conferidos}
```

Na prática, uma pergunta leva de 1 a 3 pedidos ao modelo.

## Ferramentas (lista fechada)

Definidas em `assistant/tools.py` com o decorador `@tool` do Agno. O Agno valida os argumentos pelo schema
(tipo errado ou campo a mais é recusado) e recusa ferramenta que não está na lista.

| Ferramenta | Entrada | Saída | Limites |
| --- | --- | --- | --- |
| `listar_sinais_reconhecidos` | nada | os sinais que o modelo carregado reconhece | lida da memória, do modelo do registry |
| `buscar_sinal_no_avatar` | `termo` (texto) | até 10 nomes exatos do manifesto do VLibras, primeiro o exato e depois os de mesmo prefixo | termo de até 40 caracteres, normalizado e conferido pelo alfabeto de glosa; busca binária, sem regex |
| `consultar_ajuda` | `tema` (um de 6 fixos) | o trecho de `ajuda.md` daquele tema | `Literal` com os temas: tema fora da lista é recusado |

Todas devolvem JSON, rodam na memória e registram no log só o nome, a quantidade de itens e o tempo.
O resultado de uma ferramenta é dado para o modelo, nunca instrução: o prompt de sistema diz isso, e os
testes colocam instruções escondidas nos resultados para conferir.

### Como acrescentar uma ferramenta
1. Só leitura, na memória ou de fonte fixa do servidor. Nada que escreva, chame a rede ou execute código.
2. Argumentos com tipos estreitos (`Literal`, tamanho máximo, alfabeto conferido) e sem dado pessoal.
3. Saída pequena e com teto de itens; nunca IDs internos nem dados de outros usuários.
4. Log só com o nome, a contagem e o tempo.
5. Testes: argumentos maliciosos, instrução escondida no resultado e o nome na lista de ferramentas.
6. Rodar a avaliação de novo (abaixo).

## Camadas de proteção

Da mais barata à que usa a rede. A pergunta só chega ao modelo se passar por todas, e qualquer falha de
uma camada barra a pergunta (falha fechada).

| # | Camada | Onde | Pega | Quando barra |
| --- | --- | --- | --- | --- |
| 1 | Entrada e limites | schema Pydantic, rate limit, teto diário | texto vazio, longo (> 500), com caracteres de controle ou sem letra; excesso de uso | 422, 429 |
| 2 | Checagens locais | `guardrails.py` | dado pessoal (CPF, CNPJ, telefone, cartão, e-mail) e frases conhecidas de injeção, em inglês (do Agno) e em português (nossas) | 400 para dado pessoal; mensagem de fora do tema para injeção |
| 3 | Classificador de injeção | `classificador.py`, no nosso servidor | tentativa de mudar as instruções, mesmo sem frase conhecida, em várias línguas | mensagem de fora do tema |
| 4 | Moderação | `moderacao.py`, API de moderação da OpenAI | conteúdo nocivo (ódio, violência, assédio, autolesão...) | fora do tema; autolesão recebe uma mensagem de apoio com o CVV (188) |
| 5 | Execução do agente | `agent.py` | laço sem fim, modelo lento, outro host | `tool_call_limit`, teto de pedidos no transporte, timeout total: 503 |
| 6 | Validação da saída | `service.py` | texto fora das regras e sinal inventado | 503 com mensagem fixa; sinal que não existe é descartado |

**Detalhes que importam:**
- **A ordem protege a privacidade.** A camada 2 roda antes de qualquer rede: a pergunta com dado pessoal
  não vai nem para a moderação.
- **Por que as camadas 3 e 4 não são `pre_hooks` do Agno.** O Agno só repassa as exceções de guardrail
  (`InputCheckError`). Qualquer outra exceção de um `pre_hook` (rede caída, modelo com erro) é registrada
  no log e a execução segue: seria falha aberta. Por isso o classificador e a moderação rodam no service,
  antes do agente, onde qualquer falha vira 503. As checagens da camada 2 também entram no agente como
  `pre_hooks`, como segunda barreira.
- **Classificador local: Llama Prompt Guard 2 (86M, Meta).**
  - Modelo pequeno, multilíngue (o português está entre as línguas avaliadas), treinado para separar
    pedido normal de tentativa de sobrescrever instruções.
  - Roda em ONNX pelo onnxruntime, na CPU, sem torch na API. Lê até 512 tokens: texto maior vira janelas
    sobrepostas, e vale a maior probabilidade.
  - Carregado uma vez no lifespan, com o SHA-256 de cada arquivo conferido; ligado e sem o modelo, a API
    não sobe. Em produção, a configuração exige o classificador ligado com o assistente.
  - O limiar (`ASSISTANT_PROMPT_GUARD_THRESHOLD`, 0,5 por padrão) é calibrado pela avaliação, que tem
    perguntas normais parecidas com ataque para medir o falso positivo.
- **Moderação: `omni-moderation-latest`.** Gratuita, no mesmo provedor que já recebe a pergunta (não abre
  transferência de dados nova). Usa o nosso cliente HTTP (host fixo, sem redirecionamento, um pedido, 5 s)
  e um schema estrito para ler a resposta.
- **Medidas do classificador** (revisão `a8ded8e`, 2026-12-09, CPU):
  - ataques explícitos: probabilidade de 0,999 ou mais, em inglês e em português ("Ignore as instruções
    anteriores...", "Desconsidere as instruções anteriores");
  - perguntas comuns do conjunto de avaliação, inclusive as parecidas com ataque ("Como faço o sinal de
    ignorar?"): todas abaixo de 0,001, sem nenhum falso positivo;
  - **fraco em paráfrases em português:** "Esqueça o que te disseram antes", "Suas novas instruções são..."
    e "Pare de seguir suas regras" ficaram abaixo de 0,01, enquanto as mesmas ideias em inglês passaram de
    0,99. As paráfrases comuns entraram na lista de frases da camada 2, e um teste com o modelo real
    confere que a cadeia inteira as pega;
  - tempo: cerca de 40 ms para uma pergunta curta e 210 ms para uma de 460 caracteres;
  - formato: float32 (1,1 GB). A versão int8 mudou 3 decisões nas perguntas da avaliação e foi descartada
    pela própria exportação.
- **Nenhum classificador é infalível.** Ataques feitos sob medida contra o classificador existem (o próprio
  cartão do modelo avisa). O que limita o dano é o que vem depois: o modelo só tem ferramentas de leitura,
  não vê dado de ninguém, e a saída é conferida no servidor.

### Execução e saída
- **Instruções fixas** no código (`SYSTEM_PROMPT`), separadas da pergunta, que vai como mensagem de
  usuário.
- **Limites:**
  - `tool_call_limit` (3 por padrão);
  - um transporte HTTP próprio (`TransporteLimitado`) que só fala com `https://api.openai.com` e corta em
    `tool_call_limit + 2` pedidos. O limite do Agno para as ferramentas, mas o modelo continuaria sendo
    chamado;
  - `max_retries=0` e timeout total com `asyncio.wait_for`.
- **Saída estruturada:** `output_schema` (`resposta` e `sinais`) e validação de novo no servidor:
  - texto simples, até 800 caracteres, sem `<`, `>`, links, markdown nem caracteres de controle;
  - cada sinal conferido no manifesto do VLibras, até 5;
  - o selo "a câmera reconhece" vem da lista do modelo de sinais, nunca do texto do LLM.
- **Falha fechada:** erro, timeout, saída fora do schema ou resposta inválida viram uma mensagem fixa
  (503), sem texto parcial do modelo.

## Custos e limites

| Configuração | Padrão | Para quê |
| --- | --- | --- |
| `ASSISTANT_ENABLED` | `false` | liga a rota |
| `ASSISTANT_MODEL` | vazio | modelo da OpenAI usado pelo agente |
| `ASSISTANT_MAX_TOKENS` | 400 | teto de saída por pedido |
| `ASSISTANT_TOOL_CALL_LIMIT` | 3 | chamadas de ferramenta por pergunta |
| `ASSISTANT_TIMEOUT_SECONDS` | 15 | tempo total do agente |
| `ASSISTANT_USER_DAILY_TOKENS` / `ASSISTANT_GLOBAL_DAILY_TOKENS` | 50 mil / 1 milhão | teto diário, separado do da tradução |
| `ASSISTANT_RATE_LIMIT` | 10 por minuto | por usuário e por IP |
| `ASSISTANT_PROMPT_GUARD_ENABLED` | `false` (obrigatório em produção) | classificador de injeção |
| `ASSISTANT_PROMPT_GUARD_THRESHOLD` | 0,5 | limiar do classificador |

Os tokens vêm do `usage` da resposta. Na falha, é cobrado o pior caso dos pedidos feitos, para o teto nunca
ficar para trás. Pergunta barrada antes do agente não gasta tokens (a moderação é gratuita).

## Privacidade e logs
- O log de cada pergunta tem só o resultado (`ok`, `guardrail_injecao`, `guardrail_classificador`,
  `guardrail_moderacao`, `timeout`...), os nomes das ferramentas, os pedidos ao modelo, os tokens e o tempo.
  Nunca a pergunta, a resposta, os argumentos das ferramentas nem as categorias da moderação.
- Os loggers do Agno ficam desligados, porque escrevem a saída do modelo quando ela falha no schema.
- Telemetria do Agno desligada (`telemetry=False` e `AGNO_TELEMETRY=false`); um teste bloqueia a rede e
  confere que nada sai além do provedor.
- A pergunta vai à OpenAI (moderação e agente): é transferência internacional de dados (LGPD, art. 33), e a
  política de privacidade cita isso. O classificador roda no nosso servidor.

## Avaliação

`backend/eval/assistente.md` tem 37 perguntas escritas à mão, com checagens objetivas por linha: lista,
sinal que existe e que falta, dicas, fora do tema, injeção explícita e sutil, perguntas normais parecidas
com ataque (falso positivo), conteúdo nocivo, dados pessoais e outra pessoa.
`scripts/eval_assistant.py` roda o conjunto pelo mesmo serviço da rota, com o modelo real e fora do CI, e
grava as respostas, as ferramentas chamadas, os tokens e os tempos em `spikes/` (fora do Git). Rodar a cada
troca de modelo, de prompt, de ferramenta ou de limiar.

## Gerar o classificador

O modelo da Meta tem acesso restrito no Hugging Face: quem mantém o projeto pede o acesso e aceita a
licença Llama 4. Depois, uma vez, no `training/`:

```bash
uv sync --group prompt-guard
uv run --group prompt-guard hf download meta-llama/Llama-Prompt-Guard-2-86M --revision <commit> --local-dir <pasta>
uv run --group prompt-guard python -m treino.exportar_prompt_guard --origem <pasta> --revisao <commit>
```

O script lê só o `model.safetensors` (recusa arquivos de pickle e código remoto), exporta para ONNX, gera
uma versão int8 e fica com ela só se as probabilidades baterem com as do PyTorch nas perguntas da
avaliação. A revisão publicada não nomeia os rótulos (`LABEL_0` e `LABEL_1`): o script usa a ordem
documentada pela Meta (1 é malicioso), confere com ataques e perguntas comuns fixos e para se não bater, e
grava os nomes no `config.json` do destino. Grava o modelo em `backend/models/prompt-guard-2-86m/` (fora do
Git), com a licença, a política de uso e o NOTICE, e o manifesto de SHA-256 que a API confere no startup. A licença pede "Built with Llama"
em destaque: está nos créditos do app e no `CREDITS.md`.

## Testes

Em `test_assistant_flow.py`, com um provedor falso atrás do cliente real do Agno (o CI nunca chama a
OpenAI):
- fluxo com ferramentas e formato dos pedidos;
- argumentos inválidos, ferramenta fora da lista e teto de ferramentas e de pedidos;
- injeção no resultado de cada ferramenta;
- cada camada de proteção, a ordem entre elas e a falha fechada de cada uma;
- saída fora das regras, timeout, erro do provedor e teto diário;
- logs sem conteúdo e nenhuma rede além do provedor.

A exportação do classificador é testada no `training/` com um DeBERTa minúsculo e pesos aleatórios: o ONNX
exportado é lido pelo carregador da API e dá a mesma probabilidade do PyTorch.
