# Regras de segurança

Obrigatório em todo código do projeto. Nenhuma regra pode ser pulada.

## Banco de dados
- Nunca montar SQL com f-string, `.format()` ou concatenação.
- Usar o ORM do SQLAlchemy. Se precisar de SQL bruto, só `text()` com parâmetros nomeados.
- Tabelas com dados por usuário usam RLS no PostgreSQL. O usuário atual é passado com `SET LOCAL` em cada transação.
- A API conecta com um usuário de privilégio mínimo (`DATABASE_URL`), que não é superusuário nem dono das tabelas, para o RLS não ser ignorado. As migrações rodam com o usuário dono (`DATABASE_MIGRATION_URL`).
- Tabelas com RLS usam também `FORCE ROW LEVEL SECURITY`, para a política valer até para o dono da tabela.
- Alterações de schema só via migração Alembic, nunca manual.

## API
- Rotas públicas usam UUID, nunca IDs sequenciais.
- Toda rota com ID checa se o usuário tem permissão sobre aquele recurso (anti-IDOR).
- Respostas sempre via `response_model`. Nunca devolver campos internos.
- Validar toda entrada com Pydantic: tipos, tamanhos e limites (`max_length`, `ge`, `le`, tamanho de listas).
- Schemas de entrada separados dos de saída. Os de entrada usam `extra="forbid"`, para rejeitar campos não previstos (anti mass assignment).
- CORS só com origens, métodos e headers explícitos. Nunca `*`.
- Rate limit em todas as rotas, por usuário e por IP. O armazenamento fica no Redis, para o limite valer entre os workers.
- Erros só pelas funções de `src/errors`. Nunca expor stack trace ou detalhe interno.
- Webhooks do LiveKit só são aceitos com a assinatura validada.

## Entrada
- Limite de tamanho no corpo das requisições e nas mensagens do WebSocket.
- Nomes de arquivo sempre gerados no servidor. Nunca usar o nome enviado pelo usuário no caminho (anti path traversal).
- Se o backend buscar URLs, bloquear IPs internos, loopback e de metadados da nuvem (anti SSRF).
- Evitar regex complexas sobre texto do usuário (anti ReDoS).

## Headers HTTP
Aplicados em todas as respostas pelo `main.py`:
- `Strict-Transport-Security: max-age=63072000; includeSubDomains`
- `Content-Security-Policy` com nonce por requisição. Proibido `unsafe-inline` e `unsafe-eval`.
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Permissions-Policy: camera=(self), microphone=(self)`, com os demais recursos desligados.
- `Cross-Origin-Opener-Policy: same-origin` e `Cross-Origin-Resource-Policy: same-origin`.
- O `index.html` do app usa `Referrer-Policy: same-origin` e um CSP próprio com Trusted Types
  (`require-trusted-types-for 'script'`). O player do avatar, em origem separada, tem CSP próprio
  (ver `docs/architecture.md`).

## Criptografia
- Senhas com Argon2id, usando `pwdlib` ou `argon2-cffi`. Não usar `passlib`.
- Dados sensíveis em repouso criptografados com Fernet. A chave é gerada com `Fernet.generate_key()`, nunca escrita à mão.
- Rotação de chaves com `MultiFernet`: `FERNET_KEYS` recebe as chaves separadas por vírgula, com a mais nova primeiro.
- Tokens, OTPs e chaves de API são salvos como HMAC-SHA256, nunca em texto puro.
- Comparação de segredos sempre com `hmac.compare_digest`.

## Sessão e autenticação
- Tokens em cookie `httpOnly`, `Secure` e `SameSite`, com proteção CSRF.
- JWT de acesso com vida curta.
- Refresh token com rotação a cada uso e revogação. Reuso de um refresh token já trocado revoga a sessão inteira.
- Bloqueio progressivo contra força bruta no login e no MFA.
- Login, cadastro e "esqueci a senha" devolvem a mesma mensagem, no mesmo tempo, exista ou não o e-mail (`AUTH_MIN_RESPONSE_MS`).
- Token de reset de senha de uso único, com validade curta e salvo como hash.
- Redirecionamento após o login só para rotas internas.

## Front-end
- Saída do LLM e transcrições sempre renderizadas como texto.
- Proibido `dangerouslySetInnerHTML`.
- Nada de entrada de usuário em `style` ou em classes CSS dinâmicas.

## IA e LLM
- Texto transcrito, sinais e qualquer conteúdo de usuário são dados, nunca instruções.
- Prompt de sistema separado do conteúdo do usuário. Nunca concatenar instruções com texto de usuário.
- Saída do LLM sempre validada por um schema Pydantic antes de ser usada.
- Agentes só com ferramentas de uma lista fechada. Nenhuma ferramenta escreve no banco ou executa código.
- Toda chamada de LLM tem timeout, limite de tokens e teto de gasto por usuário.
- Nunca enviar segredos, IDs internos ou dados de outros usuários ao LLM.
- Tokens do LiveKit gerados só no servidor, com expiração curta e acesso a uma sala só.

## Machine learning
- `torch.load` só com `weights_only=True`, ou pesos em `safetensors`.
- Checksum dos datasets, conferido antes do treino.
- Uploads validados por magic bytes, tamanho e duração, nunca só pela extensão.
- Contribuições de sinais ao dataset passam por revisão antes de entrar no treino (anti envenenamento).

## Segredos
- Segredos só no `.env`, que nunca é commitado. O `.env.example` tem só os nomes das variáveis.
- Todas as variáveis obrigatórias são validadas no startup em `core/config.py`. Sem elas a API não sobe.
- Nunca colocar segredos em código, logs ou commits. O pre-commit com gitleaks bloqueia commits com segredos.
- Em produção, segredos via Docker secrets, com rotação periódica.

## Logs
- Logs sem dados pessoais, tokens ou conteúdo de conversas.

## LGPD
- Consentimento registrado antes de gravar voz ou imagem.
- Usuários menores de idade exigem o consentimento de um dos pais ou responsável.
- Salvar landmarks em vez de vídeo bruto.
- Prazo de retenção definido (`DATA_RETENTION_DAYS`), com remoção automática dos dados vencidos.
- Rota para o usuário apagar os próprios dados.
- Log de auditoria de acesso e alteração de dados pessoais.

## Infraestrutura
- Containers Docker rodam como usuário não-root, sem segredos na imagem.
- Banco e Redis fora da internet, acessíveis só pela rede interna.
- Só ficam abertas a porta 443 e as portas UDP do LiveKit.

## Produção
- `/docs` e `/redoc` desligados ou protegidos por autenticação.
- Modo debug desligado.
- `/healthz` sem versões nem configuração na resposta.
- Ambientes de dev e produção separados, sem dados reais em dev.
- Backups com teste periódico de restauração.

## Processo e monitoramento
- No CI: bandit e semgrep no código, e trivy nas imagens Docker.
- Alertas para picos de respostas 401/403 e para picos de gasto com LLM.
- Resposta a vazamento de chave documentada: revogar, rotacionar, auditar o uso e avisar os afetados.

## Testes
- Toda funcionalidade nova tem teste, incluindo casos de entrada maliciosa.
- Manter `tests/test_security_hardening.py` atualizado: headers, CORS, segredos, IDOR e injection.

## Checklists de referência
- [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/), nível 2: meta de verificação para a API e o front-end.
- [OWASP Top 10 for LLM Applications](https://genai.owasp.org/llm-top-10/): riscos da camada de IA (prompt injection, saída insegura, envenenamento de dados, gasto sem limite).
