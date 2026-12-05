# Sinalume

**A comunicação não tem barreiras**

Imagine uma conversa por vídeo entre duas pessoas. Uma fala português. A outra é surda e se comunica
em Libras. A ideia do Sinalume é que cada uma fale na própria língua: a voz de uma vira Libras na tela
da outra, e os sinais, de volta, viram texto.

<!-- demo.gif: avatar sinalizando uma frase falada -->

## Por que isso importa

Libras não é português em gestos. É uma língua completa, com gramática própria, e para muitas pessoas
surdas o português é uma segunda língua. Por isso, legenda nem sempre resolve: a conversa precisa
acontecer em Libras.

Já existem boas ferramentas que levam o português para Libras, como o
[VLibras](https://www.vlibras.gov.br/). O caminho contrário, de Libras para o português numa conversa
real, ainda não tem uma solução madura. É aí que o Sinalume quer chegar.

## O que já funciona

Hoje você fala no microfone, e um avatar sinaliza a frase em Libras na tela. Tudo roda no servidor do
próprio Sinalume: o áudio é transcrito na memória e descartado, sem ser salvo, e nada da conversa vai
para terceiros.

## Para onde vamos

Próximas etapas:

1. Reconhecer sinais pela câmera e transformá-los em texto.
2. Montar a frase em português com ajuda de IA.
3. Uma tela de conversa com os dois lados.
4. A videochamada em tempo real.

O roteiro completo, com as dependências entre as etapas, está em [docs/escopo.md](docs/escopo.md).

## Desafios

Reconhecer Libras pela câmera é um problema em aberto, e ninguém hoje traduz uma conversa livre em
Libras com boa precisão. O Sinalume não promete isso. A proposta é começar pequeno, medir com honestidade
e crescer com a comunidade surda. Os desafios principais:

- **Vocabulário pequeno.** Hoje o modelo reconhece 30 sinais isolados, gravados um por vez. Uma conversa
  usa milhares.
- **Sinalização contínua.** Numa conversa, os sinais vêm emendados, e cada um muda um pouco conforme o
  sinal de antes e o de depois. Separar onde um termina e o outro começa é bem mais difícil que
  reconhecer um sinal sozinho.
- **Expressão facial.** Em Libras, o rosto faz parte da gramática: marca pergunta, negação e
  intensidade. Hoje o rosto fica de fora de propósito, porque é dado biométrico (LGPD), e por isso
  parte do sentido se perde.
- **Variação entre pessoas e regiões.** Cada pessoa sinaliza do seu jeito, e há sinais diferentes de
  uma região para outra. Um modelo que vai bem com quem ele viu pode errar com quem ele nunca viu.
- **Câmera e iluminação.** Câmera comum, pouca luz, fundo cheio de coisas ou as mãos saindo do quadro
  atrapalham o reconhecimento.
- **Poucos dados abertos de Libras.** Para fala existem milhões de horas gravadas. Para Libras, os
  conjuntos abertos têm poucas pessoas e poucos sinais.

**Quando não reconhece um sinal, o Sinalume avisa.** Abaixo de um limite de confiança, ele mostra que
não reconheceu, em vez de chutar. Se a IA que monta a frase falhar, a tela mostra a glosa, isto é, os
sinais reconhecidos, nunca uma frase inventada.

## Como funciona

As etapas com borda tracejada, marcadas "(a fazer)", ainda não existem.

```mermaid
flowchart LR
    A["Pessoa ouvinte fala"] --> B["A fala vira texto"]
    B --> C["O texto vira Libras"]
    C --> D["Avatar sinaliza para a pessoa surda"]

    E["Pessoa surda sinaliza na câmera (a fazer)"] --> F["Os sinais são reconhecidos (a fazer)"]
    F --> G["Viram uma frase em português (a fazer)"]
    G --> H["Texto e voz para a pessoa ouvinte (a fazer)"]

    classDef futuro stroke-dasharray: 6 4
    class E,F,G,H futuro
```

## Por dentro

### Diagrama técnico

```mermaid
flowchart LR
    subgraph ouvinte["Pessoa ouvinte"]
        MIC["Microfone"]
        TELA["Texto e voz na tela (a fazer)"]
    end
    subgraph surda["Pessoa surda"]
        AVATAR["Avatar do VLibras sinaliza"]
        CAM["Câmera (a fazer)"]
    end

    MIC --> STT["faster-whisper: fala vira texto"]
    STT --> GLOSA["vlibras-translator: texto vira glosa"]
    GLOSA --> AVATAR

    CAM --> MP["MediaPipe no navegador: landmarks (a fazer)"]
    MP --> CLS["Classificador de sinais (a fazer)"]
    CLS --> LLM["LLM: glosa vira frase (a fazer)"]
    LLM --> TELA
    LLM --> TTS["Piper: frase vira voz (a fazer)"]
    TTS --> TELA

    LK["LiveKit: videochamada entre os dois lados (a fazer)"]
    ouvinte -.- LK
    LK -.- surda

    classDef futuro stroke-dasharray: 6 4
    class TELA,CAM,MP,CLS,LLM,TTS,LK futuro
```

### Termos

- **Glosa** é a escrita de Libras com palavras em português, na ordem dos sinais. Por exemplo,
  "Eu fui até o mercado." vira `PASSADO EU IR ATÉ MERCADO [PONTO]` (o `[PONTO]` marca o fim da
  frase). O avatar sinaliza a glosa.
- **Landmarks** são as coordenadas das mãos e do corpo que o MediaPipe extrai da imagem. O plano é que
  só esses números cheguem ao servidor, nunca o vídeo.

### Decisões principais

- **Python 3.12.** O vlibras-translator, que gera a glosa, declara suporte só à 3.12, e a 3.12 recebe
  correções de segurança até outubro de 2028. Ver [docs/adr/005-python-3-12.md](docs/adr/005-python-3-12.md).
- **Glosa por regras como padrão, modo neural opcional.** No teste com 10 frases, o modo neural mudou o
  sentido de duas e foi cerca de 27 vezes mais lento. Ver
  [docs/adr/006-glosa-por-regras.md](docs/adr/006-glosa-por-regras.md).
- **Avatar e sinais servidos por nós.** O player do VLibras e os sinais oficiais vêm do nosso servidor,
  numa origem separada. Ver [docs/adr/004-avatar-vlibras-em-origem-isolada.md](docs/adr/004-avatar-vlibras-em-origem-isolada.md).
- **Áudio só em memória.** Ver [docs/ai-and-translation.md](docs/ai-and-translation.md).
- **Segurança em camadas.** Banco com RLS, cookies seguros, CSP e rate limit. O front nunca é barreira
  de segurança: toda regra vale e é testada no backend. Ver [docs/architecture.md](docs/architecture.md),
  [docs/architecture.md](docs/architecture.md) e [docs/security.md](docs/security.md).
- **Machine learning no tempo real; LLM na linguagem.** Reconhecer sinais precisa ser rápido e fica com
  um modelo pequeno treinado. O LLM só monta a frase, com entrada e saída fixas. Ver
  [docs/escopo.md](docs/escopo.md) e [docs/ai-and-translation.md](docs/ai-and-translation.md).

### Segurança e privacidade

- Transcrição, glosa e avatar rodam no nosso servidor; o app e o player só se conectam à própria origem
  (CSP `connect-src 'self'`).
- O áudio fica só na memória durante a requisição; o texto transcrito não vai para log.
- Nada da conversa fica guardado no navegador.
- Cada pessoa só vê os próprios dados, também no banco (RLS: o banco filtra as linhas por usuário).
- Cadastro, login e "esqueci a senha" respondem igual e em tempo parecido, exista ou não o e-mail.

As regras completas estão em [docs/security.md](docs/security.md).

### Estrutura

- `backend/`: API (FastAPI), servidor do player do avatar, scripts e testes do backend.
- `frontend/`: o app web (React), com os testes de ponta a ponta.
- `docs/`: escopo e roteiro do projeto e regras de segurança.
- `docker/`: script de inicialização do PostgreSQL usado pelo `docker-compose.yml`.
- `.github/`: CI.

A árvore detalhada está no [CLAUDE.md](CLAUDE.md).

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
uv run python -m scripts.fetch_models            # Whisper large-v3-turbo, os 23.397 sinais e o player do VLibras (~1,8 GB)
uv run python -m scripts.fetch_models --neural   # opcional: também o modelo neural do tradutor (~105 MB)
uv run python -m scripts.fetch_models --only player   # só o build do player (13,8 MB)
```

O script confere o SHA-256 de cada arquivo contra os manifestos versionados em `src/ml/checksums/` e não
executa nada do que baixa.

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
Vite repassa `/auth`, `/speech` e `/gloss` à API (por isso a API confia no `X-Forwarded-For` de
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
```

- Os testes que precisam do banco são pulados se o Postgres não estiver no ar; os que precisam dos
  modelos, se eles não tiverem sido baixados.
- O Playwright sobe a API (servindo o build) e o player sozinho, usa o Chrome instalado e cria contas de
  teste pelo fluxo real (o link de confirmação vem do Mailpit). A rota de voz é simulada nos testes de
  segurança; o teste de voz usa o WAV de `E2E_AUDIO_WAV` (nunca versionado) e os modelos.
- O CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) roda, em todo push e pull request e sem
  nenhum segredo real: os testes do backend nos dois modos, gitleaks, bandit e pip-audit; no front,
  lockfile conferido, `npm audit` (produção sem exceções; desenvolvimento com allowlist que vence),
  assinaturas dos pacotes, lint, tipos, Vitest, build sem source maps e gitleaks no build; e o Playwright
  de segurança e acessibilidade no build.

## Como contribuir

O Sinalume ainda não aceita contribuições. O repositório será aberto quando a licença do projeto for
definida (ver "Licença do Sinalume", abaixo).

- **Pessoas surdas são muito bem-vindas** para testar e orientar o projeto: dizer o que funciona, o que
  não funciona e o que faz falta numa conversa de verdade.
- **Gravações de sinais só vão entrar pelo fluxo próprio do Sinalume**, com o consentimento registrado
  antes de gravar e revisão antes de entrar no treino. Nunca por e-mail ou mensagem: por favor, não
  envie vídeos.

**Contato:**
- Parcerias e contato direto: [LinkedIn](https://www.linkedin.com/in/maycon-felipe-ba6939304).
- Dúvidas, sugestões e problemas: pelas Discussions e Issues do GitHub, quando o repositório for aberto.

Por favor, não envie vídeos de sinais por nenhum desses canais.

## Créditos e licenças

O avatar e os sinais são do VLibras (LAViD/UFPB). A lista completa de terceiros, com licenças, versões e
referências acadêmicas, está em [CREDITS.md](CREDITS.md).

### Licença do Sinalume

O Sinalume **ainda não tem licença definida**, e por isso nenhum uso, cópia ou redistribuição está
autorizado por enquanto. A escolha depende da análise das licenças do VLibras:

- os **sinais do avatar (bundles) são GPL-3.0**: distribuí-los junto com o Sinalume pode exigir que o
  projeto inteiro, ou a parte que os inclui, use uma licença compatível com a GPL-3.0;
- o **vlibras-translator é LGPL-3.0**: usado como biblioteca, sem modificações, não impõe isso;
- o **modelo pt_core_news_md é CC BY-SA 4.0** e a licença do **modelo neural** ainda precisa ser
  confirmada com o LAViD.

A licença será definida depois dessa análise, antes da primeira distribuição pública.
