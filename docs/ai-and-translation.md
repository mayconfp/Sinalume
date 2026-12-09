# IA e tradução

Como o Sinalume passa a fala para Libras e os sinais reconhecidos para português: transcrição, glosa,
frase por LLM e voz. O reconhecimento de sinais em si está em [machine-learning.md](machine-learning.md).

**Regra geral:** machine learning no laço de tempo real; LLM só na camada de linguagem, com entrada e
saída fixas. O caminho em tempo real é um pipeline, não um agente. Não há ferramentas nem decisões do
modelo sobre o que fazer a seguir (ver [adr/003](adr/003-llm-so-de-glosa-para-frase.md)).

O único agente é o assistente do guia de sinais, fora do caminho da conversa: responde perguntas sobre os
sinais e o uso do Sinalume, com ferramentas só de leitura (seção [Assistente do guia de
sinais](#assistente-do-guia-de-sinais-assistant) e [adr/011](adr/011-assistente-com-agno.md)).

## Rotas

Todas exigem sessão e CSRF, têm rate limit por usuário e por IP e respondem com `Cache-Control: no-store`.

| Rota | Entrada | Saída |
| --- | --- | --- |
| `POST /speech/transcribe` | áudio no corpo | texto e duração |
| `POST /gloss/translate` | texto | glosa, tokens e modo |
| `POST /speech/gloss` | áudio no corpo | texto, glosa, tokens e duração |
| `POST /translation/sentence` | tokens de glosa | frase e glosa |
| `POST /tts/speak` | frase | WAV |
| `POST /assistente/perguntar` | pergunta (texto, até 500) | resposta e sinais conferidos |

## Fala → texto (`speech/`)

- **Áudio no corpo bruto, não em multipart:** o `UploadFile` grava em disco acima de 1 MB, e o áudio não
  pode ir para o disco. A rota lê o corpo direto para a memória, conferindo o limite durante a leitura.
- **Validação em camadas:**
  1. tamanho (`SPEECH_MAX_BYTES`, 8 MB);
  2. magic bytes (WAV, MP3, MP4, OGG, WebM); o `Content-Type` é só dica;
  3. duração medida nas amostras decodificadas, não no cabeçalho, com o decoder parando assim que passa
     de `SPEECH_MAX_SECONDS` (30 s), contra bomba de descompressão.
- **Transcrição:** faster-whisper com o modelo `large-v3-turbo` (MIT), em português, beam 5, com VAD.
  - Sem fala detectada, o Whisper não decodifica nada e a glosa não é chamada, o que evita as
    "alucinações" conhecidas em silêncio.
  - Segmentos com `no_speech_prob` alto e `avg_logprob` baixo são descartados.
- **Captura no front:** mono, com ganho automático, em WebM/Opus a 128 kbit/s; abaixo disso, o Opus perde
  consoantes.
- **Transcrição por API (opcional):** com `TRANSCRIPTION_PROVIDER=groq`, vai só o trecho com fala, em WAV
  sem metadados, para um endereço fixo no código, sem seguir redirecionamento. É transferência
  internacional de dados (LGPD, art. 33) e só é ligada com a política de privacidade citando o provedor. O
  padrão é o Whisper local.
- **Privacidade:** o áudio só existe na memória durante a requisição. O log registra tamanho, duração e
  tempo, nunca o texto nem o áudio.

Escolha do modelo, com as medidas: [adr/007](adr/007-transcricao-whisper.md).

## Texto → glosa (`gloss/`)

**Glosa** é a escrita de Libras com palavras em português, na ordem dos sinais. Por exemplo, "Eu fui até o
mercado." vira `PASSADO EU IR ATÉ MERCADO [PONTO]`. O avatar sinaliza a glosa.

- **Tradução por regras:** `vlibras-translator` 1.3.3 (LAViD/UFPB, LGPL-3.0), cerca de 9 ms por frase.
  O modo neural do pacote é opcional, desligado por padrão, e só carrega com um loader estrito (ver
  [adr/006](adr/006-glosa-por-regras.md)).
- **Tempo verbal:** o texto é dividido em frases pelo spaCy, e cada uma recebe `PASSADO` ou `FUTURO` no
  início, pelo verbo principal.
  - A perífrase "ir + infinitivo" conta como futuro.
  - Não marca quando a frase já tem advérbio ou expressão de tempo (lista fechada, por lema e
    dependência, sem regex sobre o texto do usuário).
  - A posição do marcador ainda precisa da confirmação de alguém fluente em Libras.
- **Alfabeto de glosa:** levantado dos 23.397 nomes de sinais do VLibras (`A-Z`, `0-9`, alguns símbolos
  e as letras acentuadas usadas).
  - Cada token é conferido caractere a caractere, sem regex; o que fica fora é removido.
  - Tamanho máximo de token: 105, o maior nome de sinal.
  - Nada do texto do usuário (HTML, instruções) chega ao avatar fora desse alfabeto.
- **NFC × NFD:** 90 sinais têm o nome em NFD. No startup, o mapa NFC → nome exato é montado a partir do
  manifesto versionado dos sinais, então funciona sem os sinais baixados, inclusive no CI.

## Glosa → frase (`translation/`)

A direção Libras → português: os sinais reconhecidos formam uma glosa, e um LLM monta a frase.

- **Entrada:** de 1 a 40 tokens, cada um já no alfabeto de glosa; fora dele, a API recusa com 422 e não
  conserta. Texto livre nunca chega ao LLM.
- **Chamada ao LLM:**
  - cliente próprio com `httpx`, sem SDK, e URL fixa no código (anti-SSRF);
  - prompt de sistema fixo no código; a glosa vai como JSON na mensagem do usuário, e nada do usuário é
    concatenado às instruções;
  - nunca vão ao provedor e-mail, IDs internos ou dados de outros usuários.
- **Saída:**
  - `json_schema` estrito, só com `frase`;
  - validada de novo por Pydantic (`extra="forbid"`, 1 a 300 caracteres, sem caracteres de controle);
  - não há campo de confiança, porque a autoavaliação do modelo não serviu como sinal (veio "alta" em todas
    as frases, inclusive as ambíguas).
- **Limites:**
  - timeout (`LLM_TIMEOUT_SECONDS`) e teto de tokens por resposta (`LLM_MAX_TOKENS`);
  - teto diário de tokens por usuário (`LLM_USER_BUDGET_LIMIT`) e global (`LLM_GLOBAL_DAILY_TOKENS`),
    conferidos antes de chamar e somados pelo `usage` de cada resposta, no Redis;
  - teto atingido: 429 sem chamar o provedor.
- **Falha fechada:** timeout, erro, recusa, resposta cortada ou saída fora do schema → 503, e a tela
  mostra a **glosa**, nunca uma frase inventada.
- **Logs:** só a quantidade de tokens, o tempo e o tipo de falha; nunca a glosa nem a frase.
- **Provedor:** `LLM_PROVIDER=openai`; vazio desliga a tradução e a API sobe normalmente.

### Avaliação

- **Conjunto versionado:** [backend/eval/glosa-frase.md](../backend/eval/glosa-frase.md), com 40 glosas
  escritas à mão antes de rodar qualquer modelo, sem dado de usuário.
  - Inclui pergunta, negação, passado e futuro, número, nome próprio, verbo direcional, glosas ambíguas e
    instruções escondidas, que devem ser traduzidas e nunca obedecidas.
- **Script:** `uv run python -m scripts.eval_translation` roda o conjunto pelo mesmo cliente e prompt da
  API e marca só diferenças objetivas (igual a uma aceita, negação, pontuação final). A nota é de quem
  revisa.
- Roda a cada troca de modelo ou de prompt.
- **Resultados das rodadas exploratórias** (20 glosas, depois as 40):
  - 19 de 20 frases fiéis na primeira rodada;
  - as instruções escondidas foram traduzidas como texto, nunca obedecidas;
  - o erro mais comum foi o modelo **acrescentar tempo verbal** que a glosa não tem, o que levou à regra
    explícita do presente no prompt;
  - mais raciocínio e modelos maiores não melhoraram esta tarefa curta;
  - o teste de injeção é pequeno e não prova resistência a ataques mais elaborados.
- **Pendências:**
  - repetir a avaliação completa com o modelo de produção;
  - revisão das frases esperadas por alguém fluente em Libras.

## Frase → voz (`tts/`)

- Piper (`piper-tts` 1.8.0, GPL-3.0-or-later), só no servidor, com a voz `pt_BR-faber-medium` conferida por
  SHA-256.
- **Texto num alfabeto fechado:** letras, números, espaço e pontuação comum. O Piper lê `[[ ... ]]` como
  fonemas crus, então `<`, `[`, `{`, barra invertida, controles e emoji são recusados.
- O fonemizador tem estado global: a síntese passa por uma trava.
- No front, o som toca pela Web Audio (`decodeAudioData`), sem URL de blob nem `<audio>`; o CSP do app
  continua com `media-src 'none'`. A resposta é conferida pelo tipo, pelo tamanho e pelo cabeçalho WAV.
- Só a frase do LLM vira voz; a glosa de quando ele falha, não.

## Avatar

O avatar do VLibras recebe só a glosa (`play(glosa)`), nunca o texto, e roda numa origem isolada. Detalhes
em [architecture.md](architecture.md#player-do-avatar) e [adr/004](adr/004-avatar-vlibras-em-origem-isolada.md).

As traduções automáticas podem errar e não substituem intérprete de Libras. Os Termos de Uso do VLibras
não as autorizam em atividades educacionais, audiências, atos oficiais e produções audiovisuais. O app
mostra um aviso fixo onde a tradução aparece, e os Termos do Sinalume explicam as restrições. Cópia datada
dos Termos do VLibras: [referencias/](referencias/).

## Assistente do guia de sinais (`assistant/`)

Fica no guia "Sinais que eu reconheço" (`/sinais`), que lista os sinais do modelo carregado
(`GET /signs/vocabulario`) e mostra cada um no avatar. O assistente responde perguntas como "tem o sinal
de casa?" com um agente (Agno) que só tem ferramentas de leitura. Antes do modelo, passam:
- checagens locais de dados pessoais e de injeção;
- um classificador de injeção no nosso servidor (Llama Prompt Guard 2);
- a moderação da OpenAI.

Depois, a saída é conferida no servidor. Funcionamento, ferramentas, camadas de proteção, limites e
avaliação: [assistente.md](assistente.md). Decisão: [adr/011](adr/011-assistente-com-agno.md).

## Segurança da camada de IA

As regras estão em [security.md](security.md), seção "IA e LLM". Em resumo:
- texto transcrito, sinais e qualquer conteúdo de usuário são dados, nunca instruções;
- na tradução, o LLM só recebe glosa validada pelo alfabeto;
- o assistente só tem ferramentas de leitura de uma lista fechada, e a saída dele é conferida no servidor;
- a saída é sempre validada por schema estrito, e a frase nunca acrescenta informação que a glosa não tem;
- toda chamada tem timeout, limite de tokens e teto de gasto por usuário.
