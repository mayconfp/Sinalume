# Sinalume

[![CI](https://github.com/mayconfp/Sinalume/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/mayconfp/Sinalume/actions/workflows/ci.yml)

**A comunicação não tem barreiras**

Imagine uma conversa por vídeo entre duas pessoas. Uma fala português. A outra é surda e se comunica
em Libras. A ideia do Sinalume é que cada uma fale na própria língua: a voz de uma vira Libras na tela
da outra, e os sinais, de volta, viram texto.

### Destaques técnicos

- **Reconhecimento de sinais no próprio aparelho:** MediaPipe e duas redes GRU num worker do navegador,
  com o servidor de reserva quando o aparelho fica lento, decidido sozinho e sem gravar a câmera.
- **Fala → Libras de ponta a ponta:** faster-whisper, glosa por regras e o avatar do VLibras numa origem
  isolada.
- **LLM com travas:** recebe só glosa validada, devolve saída conferida por schema estrito, tem teto de
  gasto por pessoa e, se falhar, a tela mostra a glosa.
- **Agente de IA com guardrails em camadas:** um assistente (Agno, com tool calling) no guia de sinais.
  - Ferramentas só de leitura.
  - Antes do modelo: dados pessoais barrados no servidor, um classificador de prompt injection rodando
    localmente (Llama Prompt Guard 2 em ONNX) e a moderação da OpenAI.
  - Teto de chamadas e de gasto, e cada sinal da resposta conferido no servidor.
  - Como funciona: [seção do assistente](#assistente-do-guia-de-sinais) e
    [docs/assistente.md](docs/assistente.md).
- **Videochamada com legendas** da fala e dos sinais, pelo LiveKit.
- **Segurança como regra:** CSP com nonce e Trusted Types, RLS no PostgreSQL, MFA, rate limit no Redis e
  um teste que confere o documento de segurança contra o código.
- **Mais de 1.600 testes automatizados** (backend, treino, front e Playwright), rodando na CI.

## Por que isso importa

Libras não é português em gestos. É uma língua completa, com gramática própria, e para muitas pessoas
surdas o português é uma segunda língua. Por isso, legenda nem sempre resolve: a conversa precisa
acontecer em Libras.

Já existem boas ferramentas que levam o português para Libras, como o
[VLibras](https://www.vlibras.gov.br/). O caminho contrário, de Libras para o português numa conversa
real, ainda não tem uma solução madura. É aí que o Sinalume quer chegar.

## O que já funciona

| Tela | O que faz |
| --- | --- |
| **Falar** | Você fala no microfone e um avatar sinaliza a frase em Libras. |
| **Sinalizar** | Você sinaliza na câmera, o Sinalume reconhece cada sinal, monta a frase em português e pode lê-la em voz alta. |
| **Conversa** | Os dois lados num aparelho só: uma pessoa fala, a outra sinaliza, uma vez de cada. |
| **Chamada** | Videochamada entre duas pessoas por link de convite, com legendas da fala e dos sinais dentro da chamada. |
| **Sinais** | Lista os sinais que a câmera reconhece e mostra cada um no avatar. Um [assistente de IA](#assistente-do-guia-de-sinais) responde dúvidas ("tem o sinal de casa?") e mostra o sinal no avatar (desligado por padrão). |
| **Conta** | Senha, verificação em duas etapas (MFA), aparelhos conectados, baixar os próprios dados e apagar a conta. |

Nada da conversa fica guardado: o áudio é transcrito na memória e descartado, e a imagem da câmera nunca é
gravada. O reconhecimento roda, sempre que dá, no próprio aparelho.

### Os sinais que ele reconhece hoje

São **30 sinais isolados**, um de cada vez, mais um "nenhum sinal" para quando a mão só passa pela frente
da câmera:

> ACONTECER · ALGORITMO · ALUNO · AMARELO · AMOR · AMÉRICA · APROVEITAR · AZUL · BALA · BANCO · BANHEIRO ·
> BARULHO · BOM-DIA · CAMARÃO · CIENTISTA · CINCO · COMPUTADOR · CONHECER · ESPELHO · ESQUINA · FILHO · IA ·
> J · MAÇÃ · MEDO · MELÃO · RUIM · SAPO · VACINA · VONTADE

O vocabulário é o que os dados abertos permitem hoje (ver "Desafios"). Com **pessoas que o modelo nunca
viu**, ele acerta em média **81,8%** por pessoa (17 pessoas, deixando uma de fora do treino por vez), e
**86,8%** nos vídeos de teste separados antes do treino. Ao vivo, ainda confunde gestos comuns com
sinais (ver "Desafios").

### Aparelho primeiro, servidor quando precisa

O reconhecimento tem duas partes: tirar os pontos das mãos, do corpo e do rosto de cada quadro da câmera
(MediaPipe) e classificar o sinal a partir desses pontos (duas redes GRU pequenas). As duas rodam no
navegador, num worker separado da tela, e tentam a GPU antes da CPU.

Celular mais simples nem sempre dá conta. Por isso o Sinalume mede o próprio aparelho e decide sozinho:

- se o aparelho cai abaixo de 10 quadros por segundo, a extração passa para o servidor, sem interromper
  a pessoa: o aviso fica fixo junto da câmera;
- o quadro vai reduzido (até 640 px, em JPEG), pela mesma origem, e existe só na memória do servidor
  enquanto é processado: volta só com os números, nunca é gravado;
- a cada 30 segundos o aparelho é testado de novo, e o reconhecimento volta para ele assim que ele aguenta;
- se o servidor fica lento ou cheio, volta para o aparelho na hora;
- a pessoa pode desligar "Usar o servidor quando o aparelho estiver lento" a qualquer momento.

A troca não muda o resultado: medido em 2.385 quadros, a diferença entre extrair no aparelho e no
servidor ficou menor que a diferença entre a GPU e a CPU do próprio aparelho. Detalhes em
[docs/balanceamento.md](docs/balanceamento.md).

### Assistente do guia de sinais

Na tela **Sinais**, a pessoa pode perguntar em português, com as próprias palavras, em vez de procurar
numa lista. É um agente de IA feito com o [Agno](https://github.com/agno-agi/agno), com **tool calling**:
o modelo não responde de memória, ele consulta os dados do próprio Sinalume e responde em até 3 frases,
e os sinais da resposta aparecem no avatar.

| Pergunta | O que ele faz |
| --- | --- |
| "Quais sinais a câmera reconhece?" | consulta a lista do modelo carregado e responde |
| "Como faço o sinal de amor?" | acha AMOR e mostra no avatar, com o selo "a câmera reconhece" |
| "Tem o sinal de casa?" | busca no vocabulário do avatar: o avatar mostra, mas a câmera ainda não reconhece |
| "Por que ele não entendeu meu sinal?" | consulta a ajuda (luz, enquadramento, um sinal por vez) |
| "Qual a capital da França?" | responde com a mensagem fixa de fora do tema |

**Como o tool calling funciona.** O modelo recebe a pergunta e a descrição de cada ferramenta (nome, para
que serve e o schema dos argumentos). Quando precisa de um dado, em vez de texto ele devolve um pedido de
chamada, por exemplo `buscar_sinal_no_avatar {"termo": "casa"}`. O servidor confere os argumentos, executa
a ferramenta e devolve o resultado ao modelo, que responde ou pede outra. O Agno faz esse laço; o servidor
decide o que cada passo pode fazer. Uma pergunta leva de 1 a 3 pedidos ao modelo.

```mermaid
sequenceDiagram
    participant P as Pessoa (tela Sinais)
    participant S as Servidor
    participant A as Agente (Agno)
    participant M as LLM
    participant T as Ferramentas (só leitura)
    P->>S: pergunta
    S->>S: camadas de proteção (abaixo)
    S->>A: agente novo, sem histórico
    A->>M: instruções + pergunta + schemas das ferramentas
    M-->>A: pede buscar_sinal_no_avatar {"termo": "casa"}
    A->>T: argumentos conferidos
    T-->>A: nomes exatos encontrados (como dado)
    A->>M: resultado da ferramenta
    M-->>A: resposta estruturada {resposta, sinais}
    A-->>S: saída
    S->>S: confere texto e cada sinal
    S-->>P: resposta + sinais no avatar
```

**As ferramentas** formam uma lista fechada, e todas só leem dados que já estão na memória do servidor:
nenhuma grava em banco ou disco, chama a rede ou executa código.

| Ferramenta | O que faz | Limite |
| --- | --- | --- |
| `listar_sinais_reconhecidos` | devolve os sinais que o modelo de câmera carregado reconhece | sem argumentos |
| `buscar_sinal_no_avatar` | procura uma palavra entre os sinais que o avatar do VLibras sabe mostrar | termo de até 40 caracteres, até 10 resultados |
| `consultar_ajuda` | devolve o texto de ajuda de um tema (enquadramento, luz, vocabulário, privacidade...) | só 6 temas fixos |

**Como a busca acha o sinal.** O termo vira uma chave sem acento e em maiúsculas ("maçã" → `MACA`), com os
espaços trocados por `_`, e é conferido pelo alfabeto da glosa (qualquer outro caractere é recusado). A
busca é binária, sem regex, num índice ordenado do vocabulário do avatar: primeiro o nome exato, depois os
que começam igual. Cada resultado volta com o nome exato do sinal e o selo "a câmera reconhece", que vem
da lista do modelo de câmera, nunca do texto da IA.

**Camadas de proteção**, da mais barata à que usa a rede. Se uma barra a pergunta, o modelo não é chamado;
se uma falha, a pergunta é recusada (falha fechada):

1. **Entrada e limites:** tamanho, caracteres, rate limit e teto diário de uso por pessoa.
2. **Checagens locais**, antes de qualquer rede: dados pessoais (CPF, telefone, e-mail, cartão) e frases
   conhecidas de prompt injection, em português e em inglês.
3. **Classificador de injeção local:** Llama Prompt Guard 2 em ONNX, no nosso servidor, conferido por
   SHA-256.
4. **Moderação** da OpenAI, para conteúdo nocivo.
5. **Execução limitada:** teto de chamadas de ferramenta, teto de pedidos ao modelo no próprio cliente
   HTTP (que só fala com um host fixo), timeout e teto de gasto.
6. **Saída conferida:** schema estrito, texto simples sem links nem markdown, e cada sinal conferido no
   vocabulário do avatar (sinal inventado é descartado).

**O que ele não faz, de propósito:** não participa da tradução (que continua um pipeline fixo), não vê a
conversa nem dados de outras pessoas, não lembra perguntas anteriores e não escreve nada. Vem desligado
por padrão, e o guia funciona normalmente sem ele.

Detalhes, medidas do classificador e avaliação: [docs/assistente.md](docs/assistente.md). Por que um
agente e por que o Agno: [docs/adr/011-assistente-com-agno.md](docs/adr/011-assistente-com-agno.md).

## Para onde vamos

1. Calibrar o limite de confiança com webcams de verdade, de pessoas diferentes.
2. Validar com pessoas surdas e com intérpretes, inclusive as frases montadas pela IA.
3. Mais sinais: coleta própria, com consentimento e revisão antes do treino.
4. Publicar (servidor próprio no Brasil, com a política de privacidade revisada).

Limitações e o que falta antes de produção: [docs/limitations.md](docs/limitations.md).

## Desafios

Reconhecer Libras pela câmera é um problema em aberto, e ninguém hoje traduz uma conversa livre em
Libras com boa precisão. O Sinalume não promete isso. A proposta é começar pequeno, medir com honestidade
e crescer com a comunidade surda.

- **Vocabulário.** 30 sinais isolados. Uma conversa usa milhares, e o português → Libras (avatar) já
  cobre muito mais que o caminho contrário.
- **Dados.** Para fala existem milhões de horas gravadas. Para Libras, os conjuntos abertos têm poucas
  pessoas e poucos sinais: o modelo atual usa o MINDS-Libras e o dataset do IFCE (CC BY 4.0), e um
  terceiro (LIBRAS-EQT-UECE) só serve para uso não comercial. Pré-treinar com bases grandes de outras
  línguas de sinais (Slovo, russa; PopSign, americana) foi testado e ainda não superou o modelo atual.
- **Extração.** Tirar os pontos de cada quadro é o passo mais caro, no celular e no treino: extrair um
  dataset grande leva dias numa máquina comum. É isso que o balanceamento acima resolve ao vivo, mas
  ainda custa servidor.
- **Sinalização contínua.** Numa conversa, os sinais vêm emendados, e cada um muda um pouco conforme o
  de antes e o de depois. Hoje o Sinalume espera a mão parar entre um sinal e outro.
- **Expressão facial.** Em Libras, o rosto faz parte da gramática (pergunta, negação, intensidade). O
  modelo usa só dados derivados do rosto (52 expressões e 3 ângulos da cabeça), nunca a imagem nem a
  malha de pontos, porque rosto é dado biométrico (LGPD). Ajuda, mas parte do sentido ainda se perde.
- **Variação entre pessoas e regiões.** Cada pessoa sinaliza do seu jeito, e há sinais regionais. Um
  modelo que vai bem com quem ele viu pode errar com quem ele nunca viu, e com vídeos gravados de outro
  jeito o erro sobe.
- **O que não é sinal.** No treino, "nenhum sinal" era só a mão fora da imagem. Ao vivo, acenar, contar
  nos dedos ou coçar o rosto viram algum dos 30 sinais, quase sempre com confiança alta (medido na webcam:
  19 de 20 gestos). A correção em andamento é treinar com gravações desses gestos, só em pontos, sem vídeo.
- **Câmera e ambiente.** Pouca luz, fundo cheio de coisas ou as mãos saindo do quadro atrapalham.
- **A frase em português.** A IA que monta a frase recebe só a glosa reconhecida, e as frases esperadas
  ainda precisam da revisão de alguém fluente em Libras.

**A frase nunca é inventada.** Se a IA que monta a frase falhar, a tela mostra a glosa, isto é, os sinais reconhecidos,
nunca uma frase inventada.

As medidas do modelo e o que foi testado sem sucesso estão em [docs/machine-learning.md](docs/machine-learning.md).

## Como funciona

```mermaid
flowchart LR
    A["Pessoa ouvinte fala"] --> B["A fala vira texto"]
    B --> C["O texto vira Libras"]
    C --> D["Avatar sinaliza para a pessoa surda"]

    E["Pessoa surda sinaliza na câmera"] --> F["Os sinais são reconhecidos"]
    F --> G["Viram uma frase em português"]
    G --> H["Texto e voz para a pessoa ouvinte"]
```

## Arquitetura

### Diagrama técnico

Linha tracejada: caminho opcional.

```mermaid
flowchart LR
    subgraph aparelho["Navegador"]
        MIC["Microfone"]
        CAM["Câmera"]
        subgraph worker["Worker dos sinais"]
            MP["MediaPipe: mãos, corpo e rosto"]
            CLS["2 GRU: mãos + rosto"]
        end
        AVATAR["Avatar do VLibras (iframe isolado)"]
        TELA["Texto, legenda e voz"]
    end

    subgraph servidor["Servidor do Sinalume"]
        STT["faster-whisper: fala vira texto"]
        GLOSA["vlibras-translator: texto vira glosa"]
        MPS["MediaPipe no servidor (aparelho lento)"]
        CLSS["Classificar no servidor (aparelho lento)"]
        TTS["Piper: frase vira voz"]
        subgraph assist["Assistente do guia de sinais"]
            GUARD["Camadas de proteção: dados pessoais, Prompt Guard 2, moderação"]
            AGENTE["Agente Agno (tool calling)"]
            TOOLS["Ferramentas só de leitura: sinais reconhecidos, vocabulário do avatar, ajuda"]
        end
    end

    LLM["LLM: glosa vira frase"]
    LLMA["LLM do assistente"]
    LK["LiveKit: videochamada e legendas"]

    MIC --> STT --> GLOSA --> AVATAR
    CAM --> MP --> CLS --> TELA
    CAM -. "quadro em JPEG, só na memória" .-> MPS
    MPS -. "só os números" .-> CLS
    MP -.-> CLSS -.-> TELA
    CLS --> LLM --> TELA
    TELA --> TTS --> TELA
    aparelho <-.-> LK
    TELA -. "pergunta na tela Sinais" .-> GUARD --> AGENTE
    AGENTE <--> LLMA
    AGENTE <--> TOOLS
    AGENTE -. "resposta e sinais conferidos" .-> AVATAR
```

### Termos

- **Glosa** é a escrita de Libras com palavras em português, na ordem dos sinais. Por exemplo,
  "Eu fui até o mercado." vira `PASSADO EU IR ATÉ MERCADO [PONTO]` (o `[PONTO]` marca o fim da
  frase). O avatar sinaliza a glosa.
- **Landmarks** são as coordenadas das mãos e do corpo que o MediaPipe extrai da imagem. O classificador
  só vê esses números, mais as 52 expressões e os 3 ângulos da cabeça; nunca a imagem.

### Tecnologias

| Camada | Tecnologias |
| --- | --- |
| API | Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL (RLS), Redis, uv |
| Front | React 19, Vite, TypeScript estrito, React Router, CSS Modules, Zod |
| Voz e linguagem | faster-whisper (large-v3-turbo), vlibras-translator, LLM por API (OpenAI), Piper |
| Agente de IA | Agno (tool calling e saída estruturada), Llama Prompt Guard 2 em ONNX Runtime, moderação da OpenAI |
| Sinais | MediaPipe Tasks (navegador e servidor), GRU em PyTorch (treino), numpy e TypeScript (inferência) |
| Avatar | VLibras Player (Unity WebGL) e os sinais oficiais, servidos por nós |
| Videochamada | LiveKit |
| Qualidade | pytest, Vitest, Playwright, axe, ruff, ESLint, gitleaks, bandit, semgrep, pip-audit, npm audit |

### Documentação

| Documento | Conteúdo |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | Componentes, módulos do backend, banco e RLS, autenticação, videochamada, front, player e testes |
| [docs/balanceamento.md](docs/balanceamento.md) | Onde roda cada etapa do reconhecimento, como decide e o que vai ao servidor |
| [docs/machine-learning.md](docs/machine-learning.md) | Dados, extração, normalização, modelos, medidas e o que não funcionou |
| [docs/ai-and-translation.md](docs/ai-and-translation.md) | Fala → texto, texto → glosa, glosa → frase com LLM, voz e avaliação |
| [docs/assistente.md](docs/assistente.md) | O agente do guia de sinais: tool calling, ferramentas, camadas de guardrails, limites e avaliação |
| [docs/security.md](docs/security.md) | Todas as regras de segurança e as pendências conhecidas |
| [docs/desenvolvimento.md](docs/desenvolvimento.md) | Instalar, configurar, rodar e testar localmente |
| [docs/limitations.md](docs/limitations.md) | Limitações, o que falta antes de produção e próximos passos |
| [docs/adr/](docs/adr/) | As decisões de arquitetura, com contexto, opções e medidas |

### Segurança e privacidade

Segurança é regra do projeto, não etapa: toda regra está em [docs/security.md](docs/security.md), e um
teste confere que o documento e o código continuam batendo.

- **Nada da conversa fica guardado.** Áudio só na memória durante a requisição; transcrição, glosa e
  frase nunca vão para log, banco ou armazenamento do navegador.
- **A câmera nunca é gravada.** Só sai do aparelho quando a extração vai para o servidor, com o aviso na
  tela, e é descartada a cada quadro. Do rosto, só dados derivados, nunca a imagem nem a malha.
- **A IA só recebe a glosa**, validada por um alfabeto fechado, e a saída dela é conferida por um schema
  estrito. Texto do usuário é dado, nunca instrução.
- **Navegador trancado.** CSP com nonce por requisição e Trusted Types, sem `unsafe-*` no app e na API.
  As duas exceções (o player do avatar e o WebAssembly do MediaPipe) ficam isoladas e documentadas.
- **Contas.** Senhas com Argon2id, sessão em cookie `HttpOnly` com CSRF, MFA (TOTP), senha e segundo
  fator de novo para ações sensíveis, e as mesmas respostas, em tempo parecido, exista ou não o e-mail.
- **Banco e API.** Cada pessoa só vê os próprios dados também no banco (RLS), rate limit em toda rota e
  no WebSocket, e toda entrada validada com tamanho máximo.
- **Cadeia de suprimentos.** Dependências fixadas com hash, modelos conferidos por SHA-256 antes de
  carregar, e no CI: gitleaks, bandit, pip-audit, `npm audit` e as assinaturas dos pacotes.

### Estrutura

```
backend/     API (FastAPI), servidor do player do avatar, migrações, scripts e testes
  src/module/  auth, speech, gloss, signs, translation, tts, rooms e assistant
  eval/        conjuntos de avaliação da tradução (glosa → frase) e do assistente
frontend/    app web (React), com os testes unitários ao lado do código e os de ponta a ponta em e2e/
training/    extração, normalização, treino e exportação do classificador de sinais (fora da API)
docs/        arquitetura, segurança, modelos, limitações e decisões (adr/)
docker/      inicialização do PostgreSQL usada pelo docker-compose.yml
.github/     CI
```

### Como rodar localmente

Com [uv](https://docs.astral.sh/uv/), Node.js 24 e Docker:

```bash
cp .env.example .env                 # preencher com segredos gerados (ver o guia)
docker compose up -d --wait          # PostgreSQL, Redis e Mailpit, só em 127.0.0.1
(cd backend && uv sync && uv run python -m scripts.fetch_models && uv run alembic upgrade head)
(cd frontend && npm ci --ignore-scripts)
```

Depois, a API, o player do avatar e o front, cada um num terminal. O passo a passo completo (segredos, modelos, conta de administrador, player do avatar, build de produção
e testes) está em [docs/desenvolvimento.md](docs/desenvolvimento.md).

## Como contribuir

O código está aberto para leitura, mas ainda não aceita pull requests (ver "Licença do Sinalume",
abaixo). Dá para ajudar de outros jeitos, e eles importam mais agora do que código:

- **Pessoas surdas e intérpretes** testando e dizendo o que funciona, o que não funciona e o que faz falta
  numa conversa de verdade.
- **Revisão em Libras.** As frases que a IA deve montar a partir da glosa precisam de alguém fluente.
- **Dados.** Indicar conjuntos de Libras com licença aberta (de preferência CC BY) ou pesquisas que
  possam somar. Gravações de sinais só vão entrar pelo fluxo próprio do Sinalume, com consentimento
  registrado antes de gravar e revisão antes do treino: **por favor, não envie vídeos** por nenhum canal.
- **Ideias e problemas** pelas Discussions e Issues do GitHub.

Falhas de segurança: siga o [SECURITY.md](SECURITY.md), nunca uma issue pública.

**Contato:** parcerias e contato direto pelo [LinkedIn](https://www.linkedin.com/in/maycon-felipe-ba6939304).

## Créditos e licenças

O avatar e os sinais do avatar são do VLibras (LAViD/UFPB). O reconhecimento usa o MediaPipe (Google) e
foi treinado com o MINDS-Libras e o dataset do IFCE Campus Aracati. A lista completa de terceiros, com licenças, versões e
referências acadêmicas, está em [CREDITS.md](CREDITS.md).

### Licença do Sinalume

**Todos os direitos reservados** (ver [LICENSE](LICENSE)). O código está público para leitura, mas não tem
licença de uso: sem uma licença, ninguém está autorizado a usar, copiar, modificar ou redistribuir o
Sinalume, no todo ou em parte. Uma licença aberta pode vir depois; ela depende da análise das licenças do
VLibras:

- os **sinais do avatar (bundles) são GPL-3.0**: distribuí-los junto com o Sinalume pode exigir que o
  projeto inteiro, ou a parte que os inclui, use uma licença compatível com a GPL-3.0;
- o **vlibras-translator é LGPL-3.0**: usado como biblioteca, sem modificações, não impõe isso;
- o **modelo pt_core_news_md é CC BY-SA 4.0** e a licença do **modelo neural** ainda precisa ser
  confirmada com o LAViD.

Os componentes de terceiros continuam com as licenças deles (ver [CREDITS.md](CREDITS.md)), e os modelos
treinados seguem as licenças das bases de dados usadas no treino.
