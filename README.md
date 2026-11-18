# Sinalume

**A comunicação não tem barreiras** · Tecnologia • Libras • Acessibilidade

O Sinalume é um tradutor de conversa entre pessoas ouvintes e pessoas surdas, nas duas direções:

- **Voz → Libras:** a pessoa ouvinte fala, o sistema transcreve e gera a glosa em Libras, que um avatar sinaliza.
- **Libras → texto e voz:** a câmera capta os sinais, um classificador treinado reconhece cada sinal e o
  sistema mostra a frase em português e a fala em voz alta.

O MVP roda localmente, numa interface web, e reconhece de 10 a 20 sinais isolados. Escopo, ferramentas e
decisões estão em [docs/escopo.md](docs/escopo.md); as regras de segurança, em [docs/security.md](docs/security.md).

## Estado atual

| Parte | Situação |
| --- | --- |
| Backend FastAPI com headers de segurança, CORS, limites de corpo e rate limit (Redis) | Pronto |
| Autenticação: cadastro, verificação de e-mail, login com JWT em cookie, sessões e reset de senha | Pronto |
| MFA (TOTP), antes de qualquer ação de administrador | A fazer |
| Banco PostgreSQL com RLS, usuário de privilégio mínimo e migrações Alembic | Pronto |
| Modelos baixados e conferidos por SHA-256 (Whisper, sinais do VLibras e modelo neural opcional) | Pronto |
| Voz → texto → glosa: rotas `/speech/transcribe`, `/gloss/translate` e `/speech/gloss`, com tempo verbal por oração | Pronto |
| Front (React): cadastro, verificação de e-mail, entrar e a tela Falar | Pronto |
| Avatar sinalizando a glosa (player do VLibras em origem isolada, sinais servidos localmente) | Pronto |
| Reconhecimento de sinais (MediaPipe + classificador) | A fazer |
| Glosa → frase em português (LLM) e voz (Piper) | A fazer |
| Tela de conversa com os dois lados (Libras → texto) | A fazer |

## Como rodar localmente

Requisitos: [uv](https://docs.astral.sh/uv/) (instala o Python 3.12 do projeto sozinho), Node.js na versão
do `.node-version` (24.22.3), Docker com Compose, Git e o Chrome ou o Edge (para os testes de ponta a ponta).
Os comandos abaixo são para um terminal Bash (no Windows, o Git Bash).

### 1. Configuração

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

### 2. Banco, Redis e e-mail

```bash
docker compose up -d --wait
```

Sobe o PostgreSQL, o Redis e o Mailpit (e-mails de desenvolvimento em http://127.0.0.1:8025), todos só em
`127.0.0.1`. No primeiro start, o `docker/postgres/init/01-roles.sh` cria o usuário dono das tabelas, o
usuário da API e os bancos `sinalume` e `sinalume_test`.

### 3. Dependências e modelos

```bash
cd backend
uv sync
uv run python -m scripts.fetch_models            # Whisper small, os 23.397 sinais e o player do VLibras (~0,7 GB)
uv run python -m scripts.fetch_models --neural   # opcional: também o modelo neural do tradutor (~105 MB)
uv run python -m scripts.fetch_models --only player   # só o build do player (13,8 MB)
```

O script confere o SHA-256 de cada arquivo contra os manifestos versionados em `src/ml/checksums/` e não
executa nada do que baixa.

### 4. Migrações e conta de administrador

```bash
uv run alembic upgrade head
uv run python -m scripts.hash_password   # gera o ADMIN_PASSWORD_HASH para o .env
uv run python -m scripts.seed_admin
```

### 5. Front

```bash
cd frontend
npm ci --ignore-scripts      # sempre sem scripts de instalação (.npmrc também força isso)
```

### 6. Rodar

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

### 7. Testes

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

## Créditos

| Projeto | Uso no Sinalume | Licença |
| --- | --- | --- |
| [VLibras](https://www.vlibras.gov.br/) — LAViD/UFPB | Sinais do avatar (bundles 2018.3.1) | GPL-3.0 |
| [vlibras-translator](https://github.com/spbgovbr-vlibras/vlibras-translator-text-core) — LAViD/UFPB | Texto em português → glosa | LGPL-3.0 |
| Modelo neural do vlibras-translator (v1.3.4) — LAViD/UFPB | Glosa no modo neural (opcional) | A confirmar com o LAViD (não localizada no repositório) |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) — SYSTRAN | Transcrição de voz | MIT |
| [Whisper](https://github.com/openai/whisper) — OpenAI, convertido em [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small) | Modelo de transcrição | MIT |
| [spaCy](https://spacy.io/) e [pt_core_news_md](https://huggingface.co/spacy/pt_core_news_md) — Explosion | Análise das frases (tempo verbal) | MIT (spaCy) e CC BY-SA 4.0 (modelo) |
| [VLibras Player](https://github.com/spbgovbr-vlibras/vlibras-player-webjs) — LAViD/UFPB | Avatar que sinaliza (build Unity, sem modificação) | LGPL-3.0 |
| [Atkinson Hyperlegible Next](https://www.brailleinstitute.org/freefont/) — Braille Institute | Fonte do app | OFL-1.1 |
| [MINDS-Libras](https://huggingface.co/datasets/ibmectech/minds-libras-raw) | Dataset de sinais para o classificador (próxima etapa) | Não declarada no Hugging Face; conferir antes de usar |

### Referências acadêmicas

| Trabalho | O que aproveitamos |
| --- | --- |
| [Projeto Libras → texto e áudio (Uniube)](https://revistas.uniube.br/index.php/retii/article/download/1971/1755/7307) | Arquitetura completa: Flutter, MediaPipe, OpenCV, TensorFlow e TTS |
| [LibrasCam (Unisanta)](https://periodicosunisanta.ojsbr.com/COB/article/download/3056/2931/9529) | Separação entre app e servidor remoto de inferência |
| [TRALP (PUC-Rio)](https://www.maxwell.vrac.puc-rio.br/27393/27393.PDF) | Tradução bidirecional e silhueta na câmera para enquadrar quem sinaliza |
| [Aprendizado de máquina para sinais em Libras (IFS Lagarto)](https://sol.sbc.org.br/index.php/erbase/article/download/39317/39089) | Comparação de RNN, Random Forest e XGBoost sobre landmarks do MediaPipe |
| [Alfabeto manual com ML leve (SBC)](https://sol.sbc.org.br/index.php/wperformance/article/download/43171/42937/) | Modelo leve com MediaPipe e acurácia acima de 96% |
| [Reconhecimento de sinais com DTW (PUC Minas)](https://sol.sbc.org.br/index.php/webmedia/article/download/30299/30105) | Sinais dinâmicos no MINDS-Libras; código em [libras-sign-recognition](https://github.com/IMScience-PPGINF-PucMinas/libras-sign-recognition) |
| [Protótipo web com CNN (SBC/ENIAC)](https://sol.sbc.org.br/index.php/eniac/article/download/38855/38628) | Integração de modelo treinado com uma página web |
| [Contexto e cenário de aplicação (Leonardo Maioli)](https://leonardomaioli.github.io/computer_vision_2025/etapa1-CA/contexto-cenario-aplicacao.pdf) | Desafios reais (iluminação, fundo, ângulo, velocidade) como checklist de testes |

## Licença

O Sinalume **ainda não tem licença definida**, e por isso nenhum uso, cópia ou redistribuição está
autorizado por enquanto. A escolha depende da análise das licenças do VLibras:

- os **sinais do avatar (bundles) são GPL-3.0**: distribuí-los junto com o Sinalume pode exigir que o
  projeto inteiro, ou a parte que os inclui, use uma licença compatível com a GPL-3.0;
- o **vlibras-translator é LGPL-3.0**: usado como biblioteca, sem modificações, não impõe isso;
- o **modelo pt_core_news_md é CC BY-SA 4.0** e a licença do **modelo neural** ainda precisa ser
  confirmada com o LAViD.

A licença será definida depois dessa análise, antes da primeira distribuição pública.
