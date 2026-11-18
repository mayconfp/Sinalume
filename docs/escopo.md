# Projeto Tradutor Libras: Escopo do MVP e Ferramentas

Nov 6, 2026

## Visão geral e abordagem

O projeto é um tradutor de conversa em tempo real entre ouvintes e pessoas surdas, nas duas direções. A abordagem é híbrida: modelos prontos para tudo que já está resolvido e machine learning treinado só para reconhecer sinais de Libras, porque não existe modelo pronto e confiável para Libras → texto.

O diferencial está na direção surdo → ouvinte. Português → Libras já é coberto por Hand Talk e VLibras; Libras → texto ainda não tem um produto maduro para o público geral.

As duas direções seguem estes fluxos:

- **Voz → Libras:** microfone → transcrição (STT) → texto em português → glosa → avatar sinaliza
- **Libras → texto/voz:** webcam → pontos-chave (landmarks) → classificador de sinais → glosas → frase em português → texto na tela e voz (TTS)

## Escopo do MVP

O MVP roda localmente, numa interface web, e reconhece de 10 a 20 sinais isolados.

**Entra:**

1. **Voz → Libras:** o ouvinte fala, o sistema transcreve e o avatar sinaliza.
2. **Libras → texto/voz:** reconhecer de 10 a 20 sinais isolados pela webcam e exibir o texto ou falar a frase.
3. **Tela de conversa:** uma interface web com os dois lados da conversa, rodando local.

**Fica fora:** frases contínuas em Libras, app mobile, deploy em nuvem e expressões faciais como gramática.

## Ferramentas prontas (sem treino)

Todas as ferramentas abaixo são gratuitas e rodam localmente.

| Função | Ferramenta | Repositório |
| --- | --- | --- |
| Transcrição de voz (STT) | faster-whisper | [github.com/SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) |
| Texto → glosa em Libras | vlibras-translator 1.3.3 (LAViD-UFPB, LGPL-3.0; publicado no TestPyPI) | [github.com/spbgovbr-vlibras/vlibras-translator-text-core](https://github.com/spbgovbr-vlibras/vlibras-translator-text-core) |
| Avatar que sinaliza | react-vlibras | [github.com/djpfs/react-vlibras](https://github.com/djpfs/react-vlibras) |
| Pontos-chave de mãos, corpo e rosto | MediaPipe Holistic | [github.com/google-ai-edge/mediapipe](https://github.com/google-ai-edge/mediapipe) |
| Glosa → frase em português | LLM local (Qwen ou Llama) via Ollama, orquestrado com LangChain | [github.com/ollama/ollama](https://github.com/ollama/ollama) |
| Fala (TTS) com voz pt\_BR | Piper | [github.com/OHF-Voice/piper1-gpl](https://github.com/OHF-Voice/piper1-gpl) (o antigo rhasspy/piper foi descontinuado) |

## Machine learning (o que você treina)

Você só treina o classificador de sinais. Ele é um modelo pequeno, que roda até em CPU, sobre as sequências de landmarks que o MediaPipe já extrai.

- **Classificador:** PyTorch com LSTM ou GRU sobre as sequências de landmarks. Comece com Random Forest para validar rápido e depois evolua.
- **Dataset:** [MINDS-Libras](https://huggingface.co/datasets/ibmectech/minds-libras-raw), com 800 vídeos de 20 sinais isolados, gravados por 8 sinalizadores.
- **Referência simples:** [Jovinull/SignForest](https://github.com/Jovinull/SignForest), com MediaPipe, Random Forest e inferência pela webcam.
- **Referência mais robusta:** [IMScience-PPGINF-PucMinas/libras-sign-recognition](https://github.com/IMScience-PPGINF-PucMinas/libras-sign-recognition), que usa o MINDS-Libras.

## IA e agentes

O reconhecimento de sinais continua no ML treinado; LLMs e agentes entram na camada de linguagem e contexto. Um LLM genérico não substitui o classificador: viu pouco vídeo de Libras, o Claude recebe imagens mas não vídeo nem áudio direto, e chamar um modelo grande a cada poucos frames é caro e lento para tempo real.

**Onde os agentes entram:**

1. **Glosa → português fluente:** o classificador devolve palavras soltas ("EU IR MERCADO AMANHÃ") e o LLM monta a frase natural.
2. **Desambiguação por contexto:** o classificador manda os 3 sinais mais prováveis e o LLM escolhe o que faz sentido na conversa.
3. **Português → Libras melhor:** o LLM simplifica a frase antes do VLibras para melhorar a glosa.
4. **Fallback multimodal:** com confiança baixa no classificador, enviar alguns frames ao Claude ou ao Gemini como segunda opinião (experimental).
5. **Agente de dataset:** organizar vídeos, sugerir rótulos, rodar avaliações e apontar os sinais com mais erro.
6. **Servidor MCP:** expor o tradutor como ferramentas (`traduzir_video_libras`, `texto_para_glosa`) para qualquer agente usar.

**Modelos para acompanhar:**

- **SignGemma (Google DeepMind):** modelo dedicado a língua de sinais, mais forte em ASL → inglês. Conferir se já foi liberado e se suporta Libras.
- **Gemma 4:** multimodal, aceita texto, imagem, áudio e vídeo. Serve como comparação e, mais à frente, para fine-tuning com vídeos de Libras.

Regra prática: ML no laço de tempo real; LLMs e agentes onde alguns centésimos de segundo a mais não atrapalham.

## Stack do projeto

A stack aproveita o que você já usa no dia a dia.

| Camada | Tecnologia | Papel no projeto |
| --- | --- | --- |
| Backend | FastAPI + WebSocket | Streaming de áudio e frames entre o navegador e os modelos |
| Filas | Celery + Redis | Inferência pesada fora da requisição, se a latência pedir |
| Frontend | React | Captura de webcam e microfone, avatar VLibras e tela de conversa |
| Infraestrutura | Docker Compose | Subir backend, Redis, Ollama e frontend localmente |

## Hospedagem e streaming

Uma VPS só com CPU basta para o MVP, desde que o MediaPipe rode no navegador e o servidor receba apenas landmarks, não vídeo. O LiveKit entra como camada de comunicação em tempo real quando houver chamadas remotas.

| Ferramenta | Onde entra | Como é usada |
| --- | --- | --- |
| MediaPipe (versão web) | Navegador do usuário | Extrai os landmarks da pessoa surda e envia só os números ao servidor, o que deixa a VPS leve |
| [LiveKit](https://docs.livekit.io/agents) (servidor) | Transporte de áudio, vídeo e dados | Salas WebRTC com o ouvinte, a pessoa surda e o agente; latência baixa e cancelamento de eco; open source (Apache 2.0) e auto-hospedável |
| [LiveKit Agents](https://github.com/livekit/agents) | Agente Python dentro da sala | Pipeline STT → LLM → TTS pronto, com detecção de fim de fala; recebe landmarks pelo canal de dados e devolve texto e voz |
| FastAPI | Backend de apoio | Gera tokens de acesso às salas, expõe a API REST, roda o servidor MCP e cuida do dataset |
| API de LLM paga por uso | Camada de linguagem | Glosa → frase; tende a sair mais barata e rápida do que o Ollama numa VPS pequena |

**Fluxo numa sala do LiveKit:**

1. **Voz → Libras:** o agente recebe o áudio do ouvinte, transcreve, gera a glosa e envia pelo canal de dados; o avatar do VLibras sinaliza na tela da pessoa surda.
2. **Libras → voz:** o navegador da pessoa surda envia os landmarks; o agente classifica os sinais, o LLM monta a frase e o agente publica texto e voz na sala.

**Quando adotar o LiveKit:** numa tela só, com as duas pessoas lado a lado, o WebSocket do FastAPI resolve. O LiveKit passa a valer a pena para chamadas remotas ou para aproveitar o pipeline de voz pronto.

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

Comece pela direção voz → Libras, porque ela só usa peças prontas e entrega resultado visível rápido.

- [x] Voz → Libras: faster-whisper + vlibras-translator + avatar do VLibras funcionando de ponta a ponta
  - [x] faster-whisper e vlibras-translator validados no spike (glosa por regras × neural)
  - [x] Modelos baixados e conferidos por SHA-256 (`scripts/fetch_models.py`) e carregados no registry
  - [x] Backend com auth, banco (RLS) e rate limit
  - [x] Rotas speech/ e gloss/ (áudio → texto → glosa, com tempo verbal)
  - [x] Avatar sinalizando a glosa (player do VLibras em origem isolada) e tela Falar
- [ ] Rodar o SignForest localmente para entender o pipeline com o MediaPipe
- [ ] Baixar o MINDS-Libras e treinar o classificador (Random Forest primeiro, depois LSTM/GRU)
- [ ] Integrar o reconhecimento de sinais no FastAPI com WebSocket
- [ ] Adicionar LLM (glosa → frase) e Piper TTS
- [ ] Montar a tela de conversa com os dois lados
- [ ] Validar com pessoas surdas (associações locais ou o curso de Letras-Libras)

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

Estes trabalhos servem de base para arquitetura, escolha de modelo e testes. Cite todos no README do projeto, com link e licença.

| Trabalho | O que aproveitar |
| --- | --- |
| [Projeto Libras → texto e áudio (Uniube)](https://revistas.uniube.br/index.php/retii/article/download/1971/1755/7307) | Arquitetura completa: Flutter, MediaPipe, OpenCV, TensorFlow e TTS |
| [LibrasCam (Unisanta)](https://periodicosunisanta.ojsbr.com/COB/article/download/3056/2931/9529) | Separação entre app e servidor remoto de inferência |
| [TRALP (PUC-Rio)](https://www.maxwell.vrac.puc-rio.br/27393/27393.PDF) | Tradução bidirecional e silhueta na câmera para enquadrar quem sinaliza |
| [Aprendizado de máquina para sinais em Libras (IFS Lagarto)](https://sol.sbc.org.br/index.php/erbase/article/download/39317/39089) | Comparação de RNN, Random Forest e XGBoost sobre landmarks do MediaPipe |
| [Alfabeto manual com ML leve (SBC)](https://sol.sbc.org.br/index.php/wperformance/article/download/43171/42937/) | Modelo leve com MediaPipe e acurácia acima de 96% |
| [Reconhecimento de sinais com DTW (PUC Minas)](https://sol.sbc.org.br/index.php/webmedia/article/download/30299/30105) | Sinais dinâmicos no MINDS-Libras; código em [libras-sign-recognition](https://github.com/IMScience-PPGINF-PucMinas/libras-sign-recognition) |
| [Protótipo web com CNN (SBC/ENIAC)](https://sol.sbc.org.br/index.php/eniac/article/download/38855/38628) | Integração de modelo treinado com uma página web |
| [Contexto e cenário de aplicação (Leonardo Maioli)](https://leonardomaioli.github.io/computer_vision_2025/etapa1-CA/contexto-cenario-aplicacao.pdf) | Desafios reais (iluminação, fundo, ângulo, velocidade) como checklist de testes |

Antes de reaproveitar código ou dados, confira a licença de cada repositório e dataset.
