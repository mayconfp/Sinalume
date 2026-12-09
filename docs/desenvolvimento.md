# Desenvolvimento local

Como instalar, configurar, rodar e testar o Sinalume na própria máquina.

Requisitos: [uv](https://docs.astral.sh/uv/) (instala o Python 3.12 do projeto sozinho), Node.js na versão
do `.node-version` (24.22.3), Docker com Compose, Git e o Chrome ou o Edge (para os testes de ponta a ponta).
Os comandos abaixo são para um terminal Bash (no Windows, o Git Bash).

## 1. Configuração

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

Opcionais que usam o LLM (`LLM_PROVIDER`, `LLM_API_KEY`, com uma chave de desenvolvimento e limite de
gasto no provedor):
- **Montar frase:** `LLM_MODEL`;
- **assistente do guia de sinais:** `ASSISTANT_ENABLED=true` e `ASSISTANT_MODEL`. Desligado, o guia
  funciona sem ele. O classificador de injeção (`ASSISTANT_PROMPT_GUARD_ENABLED=true`) precisa do modelo
  exportado (`docs/assistente.md`, "Gerar o classificador"). A avaliação com o modelo real roda com
  `cd backend && uv run --offline python -m scripts.eval_assistant` e grava o resultado em `spikes/`, fora do
  Git.

## 2. Banco, Redis e e-mail

```bash
docker compose up -d --wait
```

Sobe o PostgreSQL, o Redis e o Mailpit (e-mails de desenvolvimento em http://127.0.0.1:8025), todos só em
`127.0.0.1`. No primeiro start, o `docker/postgres/init/01-roles.sh` cria o usuário dono das tabelas, o
usuário da API e os bancos `sinalume` e `sinalume_test`.

## 3. Dependências e modelos

```bash
cd backend
uv sync
uv run python -m scripts.fetch_models            # Whisper large-v3-turbo, os 23.397 sinais e o player do VLibras, MediaPipe e a voz do Piper
uv run python -m scripts.fetch_models --neural   # opcional: também o modelo neural do tradutor (~105 MB)
uv run python -m scripts.fetch_models --only player   # só o build do player (13,8 MB)
```

O script confere o SHA-256 de cada arquivo contra os manifestos versionados em `src/ml/checksums/` e não
executa nada do que baixa. O modelo de sinais não é baixado: ele sai do `training/` (ver
[training/README.md](../training/README.md)). Sem ele, as rotas de sinais respondem 503 e o resto funciona.

## 4. Migrações e conta de administrador

```bash
uv run alembic upgrade head
uv run python -m scripts.hash_password   # gera o ADMIN_PASSWORD_HASH para o .env
uv run python -m scripts.seed_admin
```

## 5. Front

```bash
cd frontend
npm ci --ignore-scripts      # sempre sem scripts de instalação (.npmrc também força isso)
```

## 6. Rodar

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

## 7. Testes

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
- O CI ([.github/workflows/ci.yml](../.github/workflows/ci.yml)) roda, em todo push e pull request e sem
  nenhum segredo real: os testes do backend nos dois modos e os do treino, gitleaks, bandit, semgrep e pip-audit; no front,
  lockfile conferido, `npm audit` (produção sem exceções; desenvolvimento com allowlist que vence),
  assinaturas dos pacotes, lint, tipos, Vitest, build sem source maps e gitleaks no build; e o Playwright
  de segurança e acessibilidade no build.
