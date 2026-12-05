# Projeto Tradutor Libras: Escopo do MVP e Ferramentas

Nov 6, 2026 · atualizado em 2026-11-26

## Visão geral e abordagem

O projeto é um tradutor de conversa em tempo real entre ouvintes e pessoas surdas, nas duas direções. O **objetivo final do MVP é uma videochamada em tempo real** entre uma pessoa ouvinte e uma pessoa surda. A etapa atual é uma tela local, que já faz a direção voz → Libras.

A abordagem é híbrida: modelos prontos para tudo que já está resolvido e machine learning treinado só para reconhecer sinais de Libras, porque não existe modelo pronto e confiável para Libras → texto.

O diferencial está na direção surdo → ouvinte. Português → Libras já é coberto por Hand Talk e VLibras; Libras → texto ainda não tem um produto maduro para o público geral.

As duas direções seguem estes fluxos:

- **Voz → Libras:** microfone → transcrição (STT) → texto em português → glosa → avatar sinaliza
- **Libras → texto/voz:** webcam → pontos-chave (landmarks) → classificador de sinais → glosas → frase em português → texto na tela e voz (TTS)

## Escopo do MVP

O MVP reconhece de 10 a 20 sinais isolados e termina numa videochamada entre as duas pessoas.

**Entra:**

1. **Voz → Libras:** o ouvinte fala, o sistema transcreve e o avatar sinaliza. (Feito, numa tela local.)
2. **Libras → texto/voz:** reconhecer de 10 a 20 sinais isolados pela webcam e exibir o texto ou falar a frase.
3. **Tela de conversa:** uma interface web com os dois lados da conversa, rodando local.
4. **Videochamada:** as duas pessoas em lugares diferentes, com o LiveKit.

**Fica fora:** frases contínuas em Libras, app mobile e expressões faciais como gramática.

## Ferramentas prontas (sem treino)

Todas rodam no nosso servidor, menos duas: o MediaPipe, que roda no navegador de quem sinaliza e envia
só os landmarks, e o LLM, que é uma API externa paga por uso (ver "IA e agentes").

| Função | Ferramenta | Repositório |
| --- | --- | --- |
| Transcrição de voz (STT) | faster-whisper | [github.com/SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) |
| Texto → glosa em Libras | vlibras-translator 1.3.3 (LAViD-UFPB, LGPL-3.0; publicado no TestPyPI) | [github.com/spbgovbr-vlibras/vlibras-translator-text-core](https://github.com/spbgovbr-vlibras/vlibras-translator-text-core) |
| Avatar que sinaliza | VLibras Player (build Unity, LGPL-3.0) com os sinais oficiais (GPL-3.0), servidos por nós | [github.com/spbgovbr-vlibras/vlibras-player-webjs](https://github.com/spbgovbr-vlibras/vlibras-player-webjs) |
| Pontos-chave de mãos e corpo | MediaPipe Tasks (`HandLandmarker` e `PoseLandmarker`), no navegador; no treino, a versão Python com os mesmos modelos | [github.com/google-ai-edge/mediapipe](https://github.com/google-ai-edge/mediapipe) |
| Glosa → frase em português | API de LLM chamada com `httpx` + Pydantic, sem SDK; Ollama como provedor opcional | [docs/ai-and-translation.md](../docs/ai-and-translation.md) |
| Fala (TTS) com voz pt\_BR | Piper | [github.com/OHF-Voice/piper1-gpl](https://github.com/OHF-Voice/piper1-gpl) (o antigo rhasspy/piper foi descontinuado) |

## Machine learning (o que você treina)

Você só treina o classificador de sinais. Ele é um modelo pequeno, que roda até em CPU, sobre as sequências de landmarks que o MediaPipe já extrai.

- **Classificador:** PyTorch com LSTM ou GRU sobre as sequências de landmarks. Comece com Random Forest para validar rápido e depois evolua.
- **Datasets** (ambos CC BY 4.0, podem ser usados com atribuição; ver [CREDITS.md](../CREDITS.md)):
  - [MINDS-Libras](https://zenodo.org/records/2667329) no Zenodo: cerca de 1.200 vídeos RGB de 20 sinais isolados, gravados 5 vezes por 12 sinalizadores, com fundo chroma key. A cópia no Hugging Face não declara licença e não é usada.
  - [dataset-libras do IFCE Aracati](https://github.com/jmsousa07/dataset-libras): 260 vídeos de 10 sinais, gravados por 9 sinalizadores (o artigo cita 10) em 3 ângulos de câmera.
  - Gravações nossas pela webcam (só landmarks), para avaliar com câmera comum e para a classe "nenhum sinal".
- **Treino:** em `training/`, fora da API; plano em [docs/machine-learning.md](../docs/machine-learning.md).
- **Referência simples:** [Jovinull/SignForest](https://github.com/Jovinull/SignForest), com MediaPipe, Random Forest e inferência pela webcam.
- **Referência mais robusta:** [IMScience-PPGINF-PucMinas/libras-sign-recognition](https://github.com/IMScience-PPGINF-PucMinas/libras-sign-recognition), que usa o MINDS-Libras.

## IA e agentes

O reconhecimento de sinais continua no ML treinado; LLMs entram na camada de linguagem. Um LLM genérico não substitui o classificador: viu pouco vídeo de Libras, o Claude recebe imagens mas não vídeo nem áudio direto, e chamar um modelo grande a cada poucos frames é caro e lento para tempo real.

Regra prática: ML no laço de tempo real; LLMs e agentes onde alguns centésimos de segundo a mais não atrapalham.

**O caminho em tempo real é um pipeline, não um agente.** Sinais → classificador → LLM → frase, com **uma** chamada de LLM de entrada e saída fixas: entra a glosa validada pelo alfabeto, sai a frase validada por um schema. Não há ferramentas nem decisões do modelo sobre o que fazer a seguir.

- **Glosa → português fluente:** o classificador devolve palavras soltas ("EU IR MERCADO AMANHÃ") e o LLM monta a frase natural. Recomendação provisória de modelo: `gpt-6.2-sol` com `reasoning_effort` `low` (0 erros de sentido nas rodadas 2 e 3 do spike, p95 de 1,3 a 1,4 s, cerca de US$ 1,09 por mil frases). Fica provisória até alguém fluente em Libras revisar as frases esperadas. Detalhes em [docs/ai-and-translation.md](../docs/ai-and-translation.md).
- **Na videochamada,** cada aparelho transcreve e reconhece no próprio lado e manda as legendas pelo canal de dados da sala. Um worker do LiveKit Agents no servidor ficou fora do MVP (`docs/architecture.md`).

**Agentes com ferramentas entram só fora da conversa:**

1. **Agente de dataset:** organizar gravações, sugerir rótulos, rodar avaliações e apontar os sinais com mais erro.
2. **Servidor MCP:** expor o tradutor como ferramentas (`traduzir_video_libras`, `texto_para_glosa`) para qualquer agente usar.
3. **Talvez, desambiguação por contexto:** o classificador manda os 3 sinais mais prováveis e o LLM escolhe o que faz sentido na conversa. Só depois de medir se ajuda.

**Ideias para avaliar depois do MVP:** o LLM simplificar a frase em português antes do VLibras, para melhorar a glosa; e, com confiança baixa no classificador, mandar alguns frames a um modelo multimodal como segunda opinião (exige revisar a privacidade, porque envia imagem a terceiros).

**Frameworks de agentes (decisão de 2026-11-18):**

- O **Agno** suporta a 3.12 (`requires-python >=3.9,<4`, licença Apache 2.0; conferido no PyPI em 2026-11-18, versão 3.2.1), mas **não entra agora**.
- Para uma chamada de LLM, basta `httpx` + Pydantic (validado no spike).
- Para a videochamada, o LiveKit Agents.
- Quando surgir o primeiro agente com várias ferramentas, um spike compara Agno, LiveKit Agents e implementação própria.

**Modelos para acompanhar:**

- **SignGemma (Google DeepMind):** modelo dedicado a língua de sinais, mais forte em ASL → inglês. Conferir se já foi liberado e se suporta Libras.
- **Gemma 4:** multimodal, aceita texto, imagem, áudio e vídeo. Serve como comparação e, mais à frente, para fine-tuning com vídeos de Libras.

## Stack do projeto

A stack aproveita o que você já usa no dia a dia.

| Camada | Tecnologia | Papel no projeto |
| --- | --- | --- |
| Backend | FastAPI (WebSocket quando entrar o reconhecimento de sinais) | API, auth e os modelos de voz e glosa |
| Filas | Celery + Redis, só se a latência pedir | Inferência pesada fora da requisição |
| Frontend | React + Vite + TypeScript | Captura de microfone (e de webcam, depois), avatar e telas |
| Infraestrutura | Docker Compose | PostgreSQL, Redis e Mailpit (só em desenvolvimento) |

## Hospedagem e streaming

Uma VPS só com CPU basta para o MVP, desde que o MediaPipe rode no navegador e o servidor receba apenas landmarks, não vídeo. O LiveKit entra como camada de comunicação em tempo real na videochamada.

| Ferramenta | Onde entra | Como é usada |
| --- | --- | --- |
| MediaPipe (versão web) | Navegador do usuário | Extrai os landmarks da pessoa surda e envia só os números ao servidor, o que deixa a VPS leve |
| [LiveKit](https://docs.livekit.io/agents) (servidor) | Transporte de áudio, vídeo e dados | Salas WebRTC com o ouvinte, a pessoa surda e o agente; latência baixa e cancelamento de eco; open source (Apache 2.0) e auto-hospedável |
| [LiveKit Agents](https://github.com/livekit/agents) | Worker Python dentro da sala | Pipeline STT → LLM → TTS pronto, com detecção de fim de fala; recebe landmarks pelo canal de dados e devolve texto e voz |
| FastAPI | Backend de apoio | Gera tokens de acesso às salas, expõe a API REST, roda o servidor MCP e cuida do dataset |
| API de LLM paga por uso | Camada de linguagem | Glosa → frase; tende a sair mais barata e rápida do que o Ollama numa VPS pequena |

**Fluxo numa sala do LiveKit:**

1. **Voz → Libras:** o worker recebe o áudio do ouvinte, transcreve, gera a glosa e envia pelo canal de dados; o avatar do VLibras sinaliza na tela da pessoa surda.
2. **Libras → voz:** o navegador da pessoa surda envia os landmarks; o worker classifica os sinais, o LLM monta a frase e o worker publica texto e voz na sala.

**Quando adotar o LiveKit:** numa tela só, com as duas pessoas lado a lado, o WebSocket do FastAPI resolve. O LiveKit entra na videochamada, a etapa final do MVP.

**Onde hospedar** (compare os preços na hora de contratar):

| Opção | Ponto forte | Cuidado |
| --- | --- | --- |
| Oracle Cloud Always Free | Grátis, com região em São Paulo | Cota A1 caiu para 2 OCPUs e 12 GB em 15/06/2026; passar do limite desativa as instâncias |
| Magalu Cloud | Brasileira, cobra em reais, latência baixa | — |
| Hetzner / Contabo | Muito baratas | Datacenters na Europa e nos EUA, latência maior para o Brasil |
| DigitalOcean | Você já usou na QuickEAM | — |

A AzuraCast não entra no projeto: ela gerencia rádio web de um para muitos, com segundos de atraso, sem vídeo e sem conversa nos dois sentidos.

**Para estudar:** [Voice AI quickstart](https://docs.livekit.io/agents/start/voice-ai.md), receita [Pipeline Translator](https://docs.livekit.io/reference/recipes/pipeline_translator.md) e o curso "LiveKit 101" no YouTube.

## Ordem de execução

**Feito:**

- [x] Voz → Libras: faster-whisper + vlibras-translator + avatar do VLibras funcionando de ponta a ponta
  - [x] faster-whisper e vlibras-translator validados no spike (glosa por regras × neural)
  - [x] Modelos baixados e conferidos por SHA-256 (`scripts/fetch_models.py`) e carregados no registry
  - [x] Backend com auth, banco (RLS) e rate limit
  - [x] Rotas speech/ e gloss/ (áudio → texto → glosa, com tempo verbal por oração)
  - [x] Avatar sinalizando a glosa (player do VLibras em origem isolada) e tela Falar
- [x] CI com testes, auditoria de dependências e testes de segurança no navegador
- [x] Spike de LLM (glosa → frase), rodadas 1 a 3

## Roteiro até o MVP

Cada item diz do que depende. Itens sem dependência podem andar em paralelo.

1. **Agora, em paralelo** (sem dependência):
   - **Treino Libras → texto** (Etapa 1 de [docs/machine-learning.md](../docs/machine-learning.md)): landmarks extraídos do MINDS-Libras e do dataset do IFCE (CC BY 4.0, com atribuição), Random Forest como linha de base e depois GRU ou LSTM, com teste em sinalizadores que não aparecem no treino. Pergunta-chave: dá para reconhecer de 10 a 30 sinais com acurácia aceitável numa webcam comum?
   - **Spike de LLM:** revisão das frases esperadas por alguém fluente em Libras e uma rodada maior (as rodadas 2 e 3 já foram feitas).
   - **Validação com pessoas surdas:** começar o contato (associações locais ou o curso de Letras-Libras).
2. **Módulo `signs/`:** MediaPipe no navegador, landmarks por WebSocket e o classificador carregado com checksum. Depende do spike Libras → texto (1).
3. **Módulo `translation/`** (glosa → frase) (feito, `docs/ai-and-translation.md`): rota, teto de gasto e "Montar frase" na tela Sinalizar. Falta rodar a avaliação com crédito na conta do LLM e a revisão das frases esperadas por alguém fluente em Libras.
4. **Tela de conversa com os dois lados, local** (feito, `docs/architecture.md`).
5. **`tts/` com o Piper** (feito, `docs/architecture.md`): a frase montada é lida em voz alta no Sinalizar e na Conversa, com a opção "Voz da frase" para desligar.
6. **MFA** (feito, Etapa 2 de [docs/machine-learning.md](../docs/machine-learning.md)): TOTP com códigos de recuperação, opcional para `USER` e obrigatório para `ADMIN` e `REVIEWER`. Ver `docs/architecture.md`.
7. **Videochamada:** `rooms/` (tokens do LiveKit), `agent/` (worker), webhooks com assinatura validada e o front com a chamada. Depende de 4 e 6. A etapa A (chamada de vídeo entre duas pessoas, com convite por link, tokens de uma sala só, webhook assinado e tela Chamada) está feita: `docs/architecture.md`. A etapa B (legendas da fala e dos sinais dentro da chamada, pelo canal de dados da sala) também: `docs/architecture.md`. O `agent/` (worker no servidor) saiu do MVP: as legendas já funcionam sem ele, e ele faria o áudio de todas as chamadas passar pelo servidor (`docs/architecture.md`).
8. **`dataset/`, consentimento, fluxo de menores e armazenamento no R2** (se houver coleta), com a **retenção agendada** (`DATA_RETENTION_DAYS`). Depende de 1 (definir o dataset) e de 6.
9. **Esqueci a senha (telas: feitas, `docs/architecture.md`), termos e política de privacidade revisados juridicamente, licença do projeto.** A licença depende das respostas do LAViD (`docs/adr/004-avatar-vlibras-em-origem-isolada.md`). A lista de senhas do SecLists já aparece na tela `/creditos`.
10. **Deploy** (VPS, nginx e Cloudflare), conforme a seção "Deploy e borda" do `docs/security.md`, com **semgrep e trivy no CI** e os **alertas** de picos de 401/403 e de gasto com LLM. Depende de 6, 7 e 9.

As pendências de segurança (retenção, semgrep, trivy e alertas) também estão listadas em `docs/security.md`, em "Pendências conhecidas".

## Desenvolvimento com Claude Code

O Claude Code consegue consultar a documentação atualizada das ferramentas enquanto desenvolve, por três caminhos que se combinam.

| Recurso | Para que serve | Como configurar |
| --- | --- | --- |
| Busca e leitura web (nativas) | Ler qualquer página de documentação pelo link | Já vem no Claude Code; basta citar a URL no pedido |
| [Plugin LiveKit para Claude Code](https://docs.livekit.io/reference/developer-tools/agent-skills/) (recomendado) | Instala de uma vez as 7 Agent Skills do LiveKit e o LiveKit Docs MCP | `/plugin marketplace add livekit/agent-skills` e depois `/plugin install livekit@livekit` |
| [LiveKit Docs MCP](https://docs.livekit.io/reference/developer-tools/docs-mcp.md) avulso | Só a documentação, sem as skills | `claude mcp add --transport http livekit-docs https://docs.livekit.io/mcp` |
| `CLAUDE.md` na raiz do repositório | Contexto fixo do projeto em toda sessão | Descrever arquitetura, stack, convenções e os links de documentação deste doc |

Use só um método para as skills do LiveKit: o plugin ou `npx skills add`, nunca os dois, para não carregar cópias duplicadas. Para receber atualizações, ative o auto-update do marketplace `livekit` em `/plugin`, na aba Marketplaces.

Para as outras bibliotecas (FastAPI, MediaPipe, PyTorch), liste no `CLAUDE.md` os links oficiais de documentação e peça para o Claude Code consultá-los antes de escrever código novo.

## Segurança e boas práticas

As regras de segurança ficam em `docs/security.md`, a fonte única, referenciada no `CLAUDE.md` para o Claude Code seguir em toda sessão. A meta não é esconder todo ID, e sim nunca expor IDs previsíveis e checar a permissão em cada acesso.

| Área | Regra | Por quê |
| --- | --- | --- |
| IDs e respostas | UUID ou ID opaco nas rotas públicas; `response_model` do Pydantic com só os campos necessários | ID sequencial permite enumerar recursos (IDOR); o schema impede vazar campos internos |
| Autorização | Checar dono ou permissão em toda rota que recebe um ID | Um ID válido não prova que o usuário pode acessar o recurso |
| RLS no PostgreSQL | Ativar quando houver dados por usuário (gravações, transcrições, dataset); passar o usuário com `SET LOCAL` por transação | Segunda camada: mesmo com bug na API, o banco não devolve linhas de outro usuário |
| Segredos | Tudo em `.env`, fora do Git; nunca chave em código ou `.mcp.json` commitado | Chaves de LLM, LiveKit e Context7 vazadas geram custo e acesso indevido |
| Autenticação | JWT de vida curta; tokens do LiveKit gerados só no servidor, com expiração curta e acesso a uma sala só | Token vazado expira rápido e não abre outras salas |
| WebSocket | Autenticar na conexão; validar formato e tamanho de cada mensagem; rate limiting | Evita abuso e mensagens malformadas derrubando o servidor |
| Privacidade (LGPD) | Consentimento explícito para gravar sinais; guardar landmarks em vez de vídeo; prazo de retenção; logs sem dados pessoais | Vídeo e voz identificam pessoas; landmarks reduzem o risco |
| LLM | Texto transcrito é dado, nunca instrução; validar a saída do LLM antes de usar | Fala ou sinal podem conter prompt injection |
| Dependências | Versões fixas; rodar `pip-audit` e `npm audit` | Pacote vulnerável é a porta de entrada mais comum |

## Referências acadêmicas

Os trabalhos que servem de base para arquitetura, escolha de modelo e testes estão em [CREDITS.md](../CREDITS.md), com link para cada um. Antes de reaproveitar código ou dados, confira a licença de cada repositório e dataset.
