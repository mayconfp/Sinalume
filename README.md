# Sinalume

**A comunicação não tem barreiras**

Imagine uma conversa por vídeo entre duas pessoas. Uma fala português. A outra é surda e se comunica
em Libras. A ideia do Sinalume é que cada uma fale na própria língua: a voz de uma vira Libras na tela
da outra, e os sinais, de volta, viram texto.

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

## Para onde vamos

1. Um guia "Sinais que eu reconheço", com o avatar mostrando cada sinal.
2. Calibrar o limite de confiança com webcams de verdade, de pessoas diferentes.
3. Validar com pessoas surdas e com intérpretes, inclusive as frases montadas pela IA.
4. Mais sinais: coleta própria, com consentimento e revisão antes do treino.
5. Publicar (servidor próprio no Brasil, com a política de privacidade revisada).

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
    end

    LLM["LLM: glosa vira frase"]
    LK["LiveKit: videochamada e legendas"]

    MIC --> STT --> GLOSA --> AVATAR
    CAM --> MP --> CLS --> TELA
    CAM -. "quadro em JPEG, só na memória" .-> MPS
    MPS -. "só os números" .-> CLS
    MP -.-> CLSS -.-> TELA
    CLS --> LLM --> TELA
    TELA --> TTS --> TELA
    aparelho <-.-> LK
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
| [docs/security.md](docs/security.md) | Todas as regras de segurança e as pendências conhecidas |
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
  src/module/  auth, speech, gloss, signs, translation, tts e rooms
  eval/        conjunto de avaliação da tradução glosa → frase
frontend/    app web (React), com os testes unitários ao lado do código e os de ponta a ponta em e2e/
training/    extração, normalização, treino e exportação do classificador de sinais (fora da API)
docs/        arquitetura, segurança, modelos, limitações e decisões (adr/)
docker/      inicialização do PostgreSQL usada pelo docker-compose.yml
.github/     CI
```

### Como rodar localmente

Requisitos: [uv](https://docs.astral.sh/uv/) (instala o Python 3.12 do projeto sozinho), Node.js na versão
do `.node-version` (24.22.3), Docker com Compose, Git e o Chrome ou o Edge (para os testes de ponta a ponta).
Os comandos abaixo são para um terminal Bash (no Windows, o Git Bash).

#### 1. Configuração

Copie o `.env.example` para `.env` na raiz e preencha os valores. O `.env` nunca vai para o Git.

```bash
cp .env.example .env
```

Gere cada segredo, nunca escreva à mão:

```bash
# JWT_SECRET_KEY, CSRF_SECRET_KEY e HMAC_SECRET_KEY (um diferente para cada)
python -c "import secrets; print(secrets.token_urlsafe(48))"

# Senhas do Postgres e do Redis (hexadecimal: entram nas URLs sem escapar)
python -c "import secrets; print(secrets.token_hex(32))"

# FERNET_KEYS (várias separadas por vírgula, a mais nova primeiro)
cd backend && uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

A API não sobe com segredos fracos, repetidos ou faltando: a configuração é validada no startup.

#### 2. Banco, Redis e e-mail

```bash
docker compose up -d --wait
```

Sobe o PostgreSQL, o Redis e o Mailpit (e-mails de desenvolvimento em http://127.0.0.1:8025), todos só em
`127.0.0.1`. No primeiro start, o `docker/postgres/init/01-roles.sh` cria o usuário dono das tabelas, o
usuário da API e os bancos `sinalume` e `sinalume_test`.

#### 3. Dependências e modelos

```bash
cd backend
uv sync
uv run python -m scripts.fetch_models            # Whisper large-v3-turbo, os 23.397 sinais e o player do VLibras, MediaPipe e a voz do Piper
uv run python -m scripts.fetch_models --neural   # opcional: também o modelo neural do tradutor (~105 MB)
uv run python -m scripts.fetch_models --only player   # só o build do player (13,8 MB)
```

O script confere o SHA-256 de cada arquivo contra os manifestos versionados em `src/ml/checksums/` e não
executa nada do que baixa. O modelo de sinais não é baixado: ele sai do `training/` (ver
[training/README.md](training/README.md)). Sem ele, as rotas de sinais respondem 503 e o resto funciona.

#### 4. Migrações e conta de administrador

```bash
uv run alembic upgrade head
uv run python -m scripts.hash_password   # gera o ADMIN_PASSWORD_HASH para o .env
uv run python -m scripts.seed_admin
```

#### 5. Front

```bash
cd frontend
npm ci --ignore-scripts      # sempre sem scripts de instalação (.npmrc também força isso)
```

#### 6. Rodar

Três processos, cada um num terminal. O player do avatar fica em **outra origem** (`127.0.0.1:8001`) de
propósito: ele precisa de `'unsafe-eval'` e não pode receber os cookies do app.

**Desenvolvimento** (app em http://localhost:5173, com recarga automática):

```bash
cd backend && FORWARDED_ALLOW_IPS=127.0.0.1 uv run python -m scripts.run_api   # API em 127.0.0.1:8000
cd backend && PLAYER_APP_ORIGIN=http://localhost:5173 uv run python -m scripts.run_player   # player em 127.0.0.1:8001
cd frontend && npm run dev
```

No desenvolvimento, `CORS_ALLOWED_ORIGINS` e `APP_PUBLIC_URL` do `.env` são `http://localhost:5173`, e o
Vite repassa as rotas da API, inclusive o WebSocket dos sinais, (por isso a API confia no `X-Forwarded-For` de
`127.0.0.1`). O CSP no desenvolvimento é só de aviso (`Report-Only`).

**Build de produção** (o mesmo que os testes de segurança usam; app em http://localhost:8000):

```bash
cd frontend && npm run build
cd backend && FRONTEND_DIST_DIR=../frontend/dist PLAYER_ORIGIN=http://127.0.0.1:8001   CORS_ALLOWED_ORIGINS=http://localhost:8000 APP_PUBLIC_URL=http://localhost:8000   uv run python -m scripts.run_api
cd backend && PLAYER_APP_ORIGIN=http://localhost:8000 uv run python -m scripts.run_player
```

A API serve o build com o CSP de verdade (nonce por requisição e Trusted Types). Os scripts `run_api` e
`run_player` sobem o uvicorn só em `127.0.0.1`, sem o header `server` e sem confiar em `X-Forwarded-For`
(a não ser dos IPs em `FORWARDED_ALLOW_IPS`).

Em `ENVIRONMENT=development`, a documentação interativa da API fica em http://127.0.0.1:8000/docs.

#### 7. Testes

```bash
cd backend
uv run pytest                              # modo test: rate limit em memória
ENVIRONMENT=development uv run pytest      # com o Redis e o Mailpit do compose

cd frontend
npm run lint && npm run typecheck && npm test          # lint com regras de segurança, tipos e Vitest
npm run build && npm run test:e2e                      # Playwright no build: segurança e acessibilidade (axe)
E2E_VOZ=1 npm run test:e2e:voz                         # ponta a ponta com fala real (local)
E2E_SERVIDOR=1 npm run test:e2e:servidor               # aparelho lento: extração vai para o servidor (local)
```

- Os testes que precisam do banco são pulados se o Postgres não estiver no ar; os que precisam dos
  modelos, se eles não tiverem sido baixados.
- O Playwright sobe a API (servindo o build) e o player sozinho, usa o Chrome instalado e cria contas de
  teste pelo fluxo real (o link de confirmação vem do Mailpit). A rota de voz é simulada nos testes de
  segurança; o teste de voz usa o WAV de `E2E_AUDIO_WAV` (nunca versionado) e os modelos.
- O CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) roda, em todo push e pull request e sem
  nenhum segredo real: os testes do backend nos dois modos e os do treino, gitleaks, bandit, semgrep e pip-audit; no front,
  lockfile conferido, `npm audit` (produção sem exceções; desenvolvimento com allowlist que vence),
  assinaturas dos pacotes, lint, tipos, Vitest, build sem source maps e gitleaks no build; e o Playwright
  de segurança e acessibilidade no build.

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

**Todos os direitos reservados** (ver [LICENSE](LICENSE)). O código está público para leitura e como portfólio, mas não tem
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
