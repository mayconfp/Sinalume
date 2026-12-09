# Arquitetura

Visão técnica do Sinalume: como as partes se ligam, onde cada etapa roda e quais garantias cada camada
dá. As regras de segurança completas estão em [security.md](security.md); as decisões, com o contexto e
as medidas, em [adr/](adr/).

## Visão geral

O Sinalume traduz uma conversa entre uma pessoa ouvinte e uma pessoa surda, nas duas direções:

- **Voz → Libras:** microfone → transcrição (faster-whisper) → glosa (vlibras-translator) → avatar do
  VLibras sinaliza a glosa.
- **Libras → português:** câmera → pontos das mãos, do corpo e do rosto (MediaPipe) → classificador de
  sinais (duas GRU) → glosa → frase em português (LLM) → texto e voz (Piper).

A abordagem é híbrida: ferramentas prontas onde o problema já está resolvido (fala, glosa, avatar, voz) e
machine learning treinado só onde não existe modelo pronto e confiável, o reconhecimento de sinais de
Libras. O LLM fica fora do laço de tempo real: recebe só a glosa reconhecida e devolve uma frase validada
(ver [ai-and-translation.md](ai-and-translation.md)).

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
        CLSS["Classificar no servidor (sem pesos no aparelho)"]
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

Linha tracejada: caminho alternativo, usado só quando o aparelho não dá conta (ver
[balanceamento.md](balanceamento.md)).

## Componentes

| Componente | Tecnologia | Papel |
| --- | --- | --- |
| API | FastAPI (Python 3.12), uvicorn | Auth, rotas de voz, glosa, sinais, tradução, voz da frase, chamadas e assistente; serve o build do front |
| Banco | PostgreSQL com RLS | Contas, sessões, MFA, chamadas e auditoria |
| Redis | Redis | Rate limit, bloqueio por força bruta, denylist de sessões, tetos de gasto do LLM (tradução e assistente) e travas |
| Front | React 19, Vite, TypeScript estrito, CSS Modules, Zod | Telas, captura de microfone e câmera, worker dos sinais |
| Player do avatar | Build Unity do VLibras, servido por `backend/src/player_server/` | Origem separada, num iframe com `sandbox` |
| Videochamada | LiveKit (`livekit-api` no servidor, `livekit-client` no front) | Áudio, vídeo e canal de dados das legendas |
| Treino | PyTorch, MediaPipe, scikit-learn (`training/`) | Extração de landmarks, normalização, treino e exportação do classificador |

## Backend

```
backend/src/
├── main.py            # criação do app, middlewares, headers de segurança, CSP, registro dos routers
├── deps.py            # aliases *Dep usados pelos routers (banco, usuário, modelos, rate limit, CSRF...)
├── core/              # config validada no startup, cliente do Redis (kv), rate limit, teto de tokens do LLM
├── db/                # sessão com o contexto do RLS, base, registro, retenção agendada
├── errors/router.py   # erros padronizados (nunca stack trace nem detalhe interno)
├── util/              # criptografia, e-mail, JWT, senhas, TOTP, tempo mínimo de resposta
├── ml/                # registry (carrega os modelos uma vez), executor de inferência, checksums
├── web/frontend.py    # entrega o build do front com CSP por requisição e Trusted Types
├── player_server/     # servidor do player do avatar (outra origem)
└── module/
    ├── auth/          # cadastro, login, sessão em cookie, CSRF, reset de senha, MFA, conta
    ├── speech/        # áudio → texto
    ├── gloss/         # texto → glosa
    ├── signs/         # classificação, vocabulário, pesos para o navegador e extração ao vivo (WebSocket)
    ├── translation/   # glosa → frase (LLM)
    ├── tts/           # frase → voz (Piper)
    ├── assistant/     # assistente do guia de sinais (Agno, ferramentas só de leitura; docs/assistente.md)
    └── rooms/         # videochamada: convite, tokens e webhook do LiveKit
```

**Convenções:**
- Cada módulo tem `router.py`, `service.py` e `schemas.py`, mais `model.py` quando tem tabela.
- Routers finos: validação e chamada ao service. A regra de negócio fica no service.
- Os routers recebem dependências só pelos aliases `*Dep` de `deps.py`.
- Schemas de entrada com `extra="forbid"`, separados dos de saída; toda rota declara `response_model`.
- Erros só pelas funções de `src/errors/router.py`.

**Cadeia de middlewares:** segurança (headers em toda resposta, inclusive erro) → limite de corpo (por
rota) → CORS (origens, métodos e headers explícitos) → rate limit → rotas.

### Modelos de IA
- O `ml/registry.py` carrega cada modelo uma vez, no lifespan, depois de conferir o SHA-256 de cada
  arquivo contra os manifestos versionados em `src/ml/checksums/`. Arquivo que não confere impede o
  carregamento.
- `scripts/fetch_models.py` baixa os modelos (Whisper, sinais e player do VLibras, MediaPipe, voz do
  Piper) e confere os hashes; não executa nada do que baixa.
- O modelo de sinais não é baixado: ele sai do `training/` (`python -m treino.exportar_signs`), em `.npz`
  lido com `allow_pickle=False`, com o hash registrado em `src/ml/checksums/signs.sha256`. Sem ele, as
  rotas de sinais respondem 503 e o resto funciona.
- A inferência roda num executor próprio (`ML_MAX_WORKERS` threads), separado do threadpool padrão, com
  fila limitada (cheia → 503 na hora) e timeout por rota. No timeout a resposta sai, mas a thread termina
  em segundo plano; a vaga só é devolvida quando ela termina, então isso não acumula.

### Banco e RLS
- Três papéis do PostgreSQL, criados por `docker/postgres/init/01-roles.sh`:
  - `postgres`: só o init do container;
  - `sinalume_owner`: dono das tabelas; usado pelo Alembic (`DATABASE_MIGRATION_URL`) e pelos scripts de
    operação;
  - `sinalume_app`: a API (`DATABASE_URL`), sem superusuário, sem `BYPASSRLS` e sem ser dono de nada.
- Grants explícitos por tabela nas migrações, sem `ALTER DEFAULT PRIVILEGES`: tabela nova sem grant fica
  inacessível à API.
- Toda tabela com dado por usuário tem RLS com `FORCE ROW LEVEL SECURITY`. A cada transação autenticada,
  a sessão chama `set_config('app.user_id', :uid, true)` (o equivalente parametrizável do `SET LOCAL`).
  Sem contexto, nenhuma linha passa.
- Operações sem usuário no contexto (login, refresh, reset e verificação de e-mail) passam por funções
  `SECURITY DEFINER` de escopo mínimo, com `search_path` fixo e `EXECUTE` só para o `sinalume_app`. A
  rotação do refresh é atômica no próprio banco (`SELECT ... FOR UPDATE`).
- Alterações de schema só por migração Alembic (`backend/alembic/versions/`).
- Retenção agendada (`DATA_RETENTION_DAYS`): uma função do banco apaga só o vencido (sessões mortas,
  tokens de uso único e chamadas encerradas).

Decisão e alternativas: [adr/009](adr/009-rls-e-usuario-de-privilegio-minimo.md).

### Autenticação e conta
- **Senhas:** Argon2id (`pwdlib`); política de senha com a lista de senhas comuns do SecLists.
- **Sessão em cookie:**
  - `__Host-sl_at`, o JWT de acesso (HS256 com algoritmo fixo, `iss` e `aud` conferidos, 10 min);
  - `__Secure-sl_rt`, o refresh (14 dias, `Path=/auth`), salvo no banco só como HMAC-SHA256;
  - todos `HttpOnly`, `Secure` e `SameSite=Strict`.
- **Refresh:** rotação a cada uso; reuso de um token já trocado revoga a família inteira.
- **Logout:** a sessão vai para uma denylist no Redis, com TTL igual à vida restante do token de acesso.
- **CSRF:** double submit com o cookie `__Host-sl_csrf` (o único legível pelo JavaScript),
  `HMAC(CSRF_SECRET_KEY, sid + nonce)` e `hmac.compare_digest`. Antes do login, conferência de
  `Origin`/`Referer`.
- **Força bruta:** contadores por e-mail (HMAC) e por IP no Redis. Bloqueio progressivo: 5 falhas, depois
  1 min, dobrando até 1 h; 30 falhas por IP em 15 min bloqueiam o IP. Redis fora do ar → 503 (fail-closed).
- **Anti-enumeração:** login, cadastro e "esqueci a senha" devolvem a mesma mensagem.
  - Cadastro e "esqueci a senha" respondem depois de um tempo mínimo (`AUTH_MIN_RESPONSE_MS`, 400 ms).
  - O login faz o mesmo trabalho nos dois casos (Argon2 contra um hash fictício).
  - Ver [adr/010](adr/010-respostas-de-auth-em-tempo-constante.md).
- **Reset de senha:** token de uso único, curto, salvo como hash, entregue no fragmento da URL (não chega a
  log nem ao `Referer`).
- **MFA (TOTP):**
  - SHA-1, 6 dígitos, 30 s, tolerância de ±1 passo;
  - anti-replay para a janela inteira (o último passo aceito fica no banco, com troca atômica);
  - 10 códigos de recuperação de uso único, salvos como HMAC;
  - o mesmo bloqueio progressivo do login;
  - opcional para usuários comuns e obrigatório para os papéis administrativos.
- **Ações sensíveis** (baixar os próprios dados, trocar a senha, apagar a conta, desligar o MFA, gerar
  códigos novos): pedem a senha no próprio pedido e, com MFA ativo, o segundo fator. Cada download dos
  dados é avisado por e-mail, sem dado exportado nem IP.
- **Redirecionamento após o login** só para rotas internas.

### Rate limit
- Middleware ASGI próprio (`core/rate_limit.py`) sobre a biblioteca `limits`, com armazenamento no Redis
  para valer entre os workers (memória só em `ENVIRONMENT=test`).
- Limite global por IP, mais limites por rota, por usuário e por IP, conferidos no service.
- No WebSocket, a conexão fecha antes do `accept`. Redis fora do ar → 503.
- Ver [adr/008](adr/008-rate-limit-asgi-no-redis.md).

### Videochamada
- `rooms/`: chamada de duas pessoas com convite por link.
  - O convite tem 32 bytes aleatórios, salvo como HMAC, de uso único, vale 15 min e vai no fragmento da
    URL. Convite novo anula o anterior.
  - Qualquer falha devolve a mesma mensagem: "Convite inválido ou vencido".
- Tokens do LiveKit gerados só no servidor, de uma sala só e com expiração curta
  (`LIVEKIT_TOKEN_TTL_SECONDS`). O webhook do LiveKit só é aceito com a assinatura validada.
- Três tabelas (`calls`, `call_participants`, `call_invites`) com RLS e `FORCE`; toda rota com ID confere
  se a pessoa participa da chamada (anti-IDOR).
- **Legendas:** cada aparelho transcreve a própria fala e reconhece os próprios sinais, reaproveitando as
  rotas `speech/`, `signs/` e `translation/`.
  - Envia o texto pelo canal de dados da sala (tópico `sinalume-legenda`, JSON versionado de até 2 KB).
  - Quem recebe descarta mensagem que não venha de participante remoto, de outro tópico, grande demais
    ou fora do schema (Zod).
  - A legenda é sempre mostrada como texto e nunca vai ao LLM. Nada é guardado: só as últimas 30, na
    memória da tela.
- O reconhecimento e a gravação usam uma cópia (`track.clone()`) das tracks que a chamada já publica, sem
  pedir a câmera duas vezes.

## Front-end

```
frontend/src/
├── api/        # cliente da API (só caminhos internos) e schemas Zod (jitless) de cada resposta
├── screens/    # telas (Falar, Sinalizar, Conversa, Chamada, guia de sinais, Conta, auth, Termos...)
├── ui/         # componentes de interface
├── sessao/     # estado da sessão e renovação do token
├── gravacao/   # captura do microfone
├── signs/      # worker dos sinais, classificador, balanceador e canal com o servidor
├── chamada/    # sala do LiveKit, prévia da câmera, legendas
├── player/     # iframe do avatar e a ponte postMessage
├── security/   # Trusted Types e utilitários de segurança
├── lib/        # utilitários
└── styles/     # tokens de design e base
```

- O front nunca é barreira de segurança: toda regra vale e é testada no backend.
- Toda resposta da API é validada com Zod (`jitless`) antes de ser usada; transcrições, glosas, frases e
  legendas são renderizadas sempre como texto.
- APIs perigosas do DOM (`innerHTML`, `dangerouslySetInnerHTML`, `eval`, `new Function`...) são erro de
  lint, e um teste impede desligar essas regras.
- Nada sensível no navegador: transcrição, glosa e dados da conversa nunca vão para `localStorage`,
  `sessionStorage`, IndexedDB, Cache Storage ou console. Sem service worker.
- Microfone e câmera só por ação da pessoa, com indicador visível; as tracks são liberadas ao parar, ao
  trocar de rota e com a aba oculta.
- **CSP do build:** a API entrega o `index.html` com nonce por requisição, Trusted Types
  (`require-trusted-types-for 'script'`), `form-action 'none'` e `frame-ancestors 'none'`. No
  desenvolvimento, o CSP só avisa (`Report-Only`).
- **Design:** tokens por papel, com tema claro e escuro pelo aparelho, tipografia fluida, navegação
  adaptada a quatro tamanhos de tela e movimento reduzido respeitado. Fontes e ícones servidos pela própria
  origem. Um teste do build guarda as regras do design (`frontend/scripts/design.test.mjs`).

### Worker dos sinais
- O MediaPipe roda num Web Worker dedicado (`signs/signs-worker.ts`), sem DOM nem cookies, que só fala com a
  própria origem. Ele recebe quadros e devolve pontos, tensores ou o sinal classificado; o formato das
  mensagens é conferido dos dois lados (`signs/mensagens.ts`).
- O MediaPipe é WebAssembly e precisa de `'wasm-unsafe-eval'`. Só a resposta do script do worker
  (`/assets/signs-worker-<hash>.js`) recebe essa palavra, num CSP próprio: `default-src 'none'; script-src
  'self' 'wasm-unsafe-eval'; connect-src 'self'; base-uri 'none'`. Nunca `'unsafe-eval'`: o código do
  MediaPipe 1.2.3 foi lido e não usa `eval` nem `new Function`.
- O app cria o worker por uma política de Trusted Types própria (`signs-worker`), que só aceita a URL do
  worker do build; o CSP do app libera `worker-src 'self'` e só essa política.
- Os `.task` e os `.wasm` saem do build, na própria origem, conferidos por SHA-256; nenhum CDN.
- Testes: o e2e `sinais.spec.mjs` roda o reconhecimento no build com câmera falsa e falha com qualquer
  requisição externa ou violação de CSP.

### Player do avatar
- O build Unity do VLibras roda numa **origem separada** (`player_server/`), num iframe com `sandbox`,
  `allow=""` e `referrerpolicy="no-referrer"`. Ele não recebe os cookies do app.
- Ele precisa de `'unsafe-eval'` (o Unity chama os próprios callbacks por `eval`). Essa exceção vale só
  nessa origem; o CSP do app e o da API continuam sem `unsafe-*`.
- App e player conversam só por `postMessage`, com `targetOrigin` explícito, e os dois lados conferem a
  origem, a janela e o formato da mensagem. O player recebe só glosa validada pelo alfabeto, nunca texto
  livre.
- Os sinais (bundles) são servidos pelo nosso servidor, conferidos por SHA-256: o servidor do VLibras não
  recebe o IP nem a sequência de sinais de quem usa o app.
- Ver [adr/004](adr/004-avatar-vlibras-em-origem-isolada.md).

## Testes

- **Backend:** pytest, um arquivo por fluxo (`backend/tests/test_<modulo>_flow.py`), contra o Postgres e o
  Redis do `docker-compose.yml`; roda em `ENVIRONMENT=test` (rate limit em memória) e `development`.
  - `test_security_hardening.py` cobre headers, CORS, segredos, IDOR e injection.
  - `test_security_doc.py` confere que o [security.md](security.md) e o código continuam batendo.
- **Front:** Vitest ao lado do código (`*.test.ts(x)`); Playwright no build de produção para segurança
  (CSP, Trusted Types, headers, requisições externas), acessibilidade (axe), visual e o fluxo dos sinais
  com câmera falsa.
- **Paridade entre linguagens:** fixtures gerados pelo `training/` garantem que a normalização em
  TypeScript, a GRU em numpy e a GRU em TypeScript dão o mesmo resultado que o PyTorch, e testes impedem que
  os fixtures fiquem desatualizados.
- **CI** (`.github/workflows/ci.yml`), sem nenhum segredo real:
  - backend nos dois modos, com pip-audit;
  - treino;
  - front: lockfile, `npm audit`, assinaturas dos pacotes, lint, tipos, Vitest e build sem source maps;
  - gitleaks, bandit e semgrep;
  - Playwright de segurança e acessibilidade.
