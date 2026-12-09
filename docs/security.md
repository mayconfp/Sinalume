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
A API (`main.py`) e o servidor do player (`player_server/app.py`) aplicam os headers em todas as
respostas, inclusive as de erro.

Em todas as origens:
- `Strict-Transport-Security: max-age=63072000; includeSubDomains`
- `Content-Security-Policy` com nonce por requisição. Proibido `unsafe-inline` e `unsafe-eval`, com uma
  única exceção (abaixo). `'wasm-unsafe-eval'` só no worker do reconhecimento de sinais (abaixo).
- `X-Content-Type-Options: nosniff`
- `Cross-Origin-Resource-Policy: same-origin`
- `Cache-Control: no-store`, menos nos arquivos de `/assets/` do build, que têm hash no nome.
- Sem o header `Server`.

Por origem:

| | API | App (`index.html` do build) | Player do avatar |
| --- | --- | --- | --- |
| `Referrer-Policy` | `strict-origin-when-cross-origin` | `same-origin` | `no-referrer` |
| `Permissions-Policy` | `camera=(self), microphone=(self)`, os demais desligados | igual à API | todos desligados |
| Moldura | `X-Frame-Options: DENY` e `frame-ancestors 'none'` | igual à API | sem `X-Frame-Options`; `frame-ancestors` só com a origem do app |
| `Cross-Origin-Opener-Policy` | `same-origin` | `same-origin` | não se aplica (conteúdo de iframe) |
| CSP | `default-src 'none'`, nonce | nonce, Trusted Types (`require-trusted-types-for 'script'`), `form-action 'none'` | ver a exceção abaixo |

**Exceção do `unsafe-eval`, só no player do avatar.** O build Unity do player do VLibras chama os
próprios callbacks por `eval`; sem `'unsafe-eval'`, o avatar não funciona. Por isso, e só por isso, o
CSP do player tem `'unsafe-eval'`, com estas condições obrigatórias:
- o player fica numa origem separada do app e da API, e não recebe os cookies do app;
- o app o abre num iframe com `sandbox`, `allow=""` e `referrerpolicy="no-referrer"`;
- a comunicação é só por `postMessage`, com a origem, a janela e o formato da mensagem conferidos dos
  dois lados.

O CSP do app e o da API continuam sem `unsafe-*`. A exceção não vale para nenhuma outra origem. Motivo,
teste e plano de saída: `docs/adr/004-avatar-vlibras-em-origem-isolada.md`.

**Exceção do `wasm-unsafe-eval`, só no worker dos sinais.** O MediaPipe, que tira os pontos das mãos, do
corpo e do rosto da câmera, é WebAssembly; sem `'wasm-unsafe-eval'`, o navegador não o compila. Por isso,
e só por isso, o script do worker (`/assets/signs-worker-<hash>.js`) recebe um CSP próprio,
`default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; base-uri 'none'`, com
estas condições obrigatórias:
- só a resposta do worker tem a palavra; o `index.html`, os outros arquivos e a API continuam sem `unsafe-*`;
- nunca `'unsafe-eval'`: `'wasm-unsafe-eval'` libera só compilar WebAssembly, não `eval` de texto (o
  código do MediaPipe 1.2.3 foi lido: sem `eval` nem `new Function`);
- o worker não tem DOM nem cookies e só fala com a própria origem; recebe quadros e devolve pontos e
  tensores, com o formato das mensagens conferido dos dois lados;
- o app cria o worker por uma política de Trusted Types própria (`signs-worker`), que só aceita a URL do
  worker do build; o CSP do app libera `worker-src 'self'` e só essa política.

Motivo e testes: `docs/architecture.md`, seção "Worker dos sinais".

## Criptografia
- Senhas com Argon2id, usando `pwdlib` ou `argon2-cffi`. Não usar `passlib`.
- Dados sensíveis em repouso criptografados com Fernet. A chave é gerada com `Fernet.generate_key()`, nunca escrita à mão.
- Rotação de chaves com `MultiFernet`: `FERNET_KEYS` recebe as chaves separadas por vírgula, com a mais nova primeiro.
- Tokens, OTPs e chaves de API são salvos como HMAC-SHA256, nunca em texto puro.
- Comparação de segredos sempre com `hmac.compare_digest`.

## Sessão e autenticação
- Tokens de sessão (acesso e refresh) em cookie `HttpOnly`, `Secure` e `SameSite`, com proteção CSRF.
  O cookie do token CSRF é o único legível pelo JavaScript, de propósito (double submit), e vale só
  junto com a sessão.
- JWT de acesso com vida curta.
- Refresh token com rotação a cada uso e revogação. Reuso de um refresh token já trocado revoga a sessão inteira.
- Bloqueio progressivo contra força bruta no login e no MFA.
- Ações sensíveis (baixar os próprios dados, trocar a senha, apagar a conta, desligar o MFA e gerar
  códigos novos) pedem a senha no próprio pedido e, com o MFA ativo, também o segundo fator, com os mesmos
  bloqueios progressivos. Cada download dos dados é avisado por e-mail, sem nenhum dado exportado nem o IP.
- Login, cadastro e "esqueci a senha" devolvem a mesma mensagem, em tempo parecido, exista ou não o e-mail.
  Cadastro e "esqueci a senha" respondem depois de um tempo mínimo (`AUTH_MIN_RESPONSE_MS`); o login
  faz o mesmo trabalho nos dois casos.
- Token de reset de senha de uso único, com validade curta e salvo como hash.
- Redirecionamento após o login só para rotas internas.

## Front-end
- O front nunca é barreira de segurança. Toda regra vale e é testada no backend; a validação no front
  é só para avisar antes de enviar.
- Saída do LLM e transcrições sempre renderizadas como texto.
- Proibido `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`,
  `srcdoc`, `createContextualFragment`, `eval`, `new Function` e afins. Todos são erro de lint, e um
  teste impede desligar essas regras.
- Nada de entrada de usuário em `style` ou em classes CSS dinâmicas.
- CSP do build com nonce por requisição, Trusted Types, `form-action 'none'` e `frame-ancestors 'none'`.
  O CSP vale e é testado no build; no desenvolvimento ele só avisa (`Report-Only`).
- Nada sensível no navegador: transcrição, glosa e dados da conversa nunca vão para `localStorage`,
  `sessionStorage`, IndexedDB, Cache Storage ou console. Sem service worker.
- Nenhum segredo em variáveis `VITE_*`.
- O cliente da API só aceita caminhos internos (cookies e token CSRF nunca saem da origem). Respostas
  validadas com Zod, em modo `jitless`, antes de usar.
- `postMessage` sempre com `targetOrigin` explícito. Ao receber, conferir a origem, a janela de origem e
  o formato da mensagem.
- Microfone (e câmera, quando houver) só por ação do usuário, com indicador visível. As tracks são
  liberadas ao parar, ao trocar de rota e com a aba oculta.
- Iframe do player com `sandbox`, `allow=""` e `referrerpolicy="no-referrer"`.
- O player não guarda sinais no navegador (fora do cache do Unity e com `no-store`) e tem o console
  silenciado.
- Links externos só com `http:` ou `https:` e `rel="noopener noreferrer"`. O `next` depois do login
  só aceita rotas internas.
- Sem source maps públicos, sem analytics e sem scripts de terceiros. Fontes e ícones servidos pela
  própria origem.
- Formulários com `autocomplete` correto e sem `maxLength` no campo de senha.

## IA e LLM
- Texto transcrito, sinais e qualquer conteúdo de usuário são dados, nunca instruções.
- Prompt de sistema separado do conteúdo do usuário. Nunca concatenar instruções com texto de usuário.
- No caminho de tradução, o LLM só recebe glosa validada pelo alfabeto de glosa, nunca texto livre.
- Saída do LLM sempre validada por um schema Pydantic estrito antes de ser usada. O LLM nunca
  acrescenta informação que a glosa não tem.
- A autoavaliação de confiança do próprio modelo não é usada como sinal.
- Se o LLM falhar (erro, timeout, saída inválida ou teto atingido), a tela mostra a glosa, nunca uma
  frase inventada.
- Agentes só com ferramentas de uma lista fechada. Nenhuma ferramenta escreve no banco ou executa código.
- Todo agente também tem: limite de passos por execução; registro de cada chamada de ferramenta, sem
  conteúdo pessoal; teste de prompt injection para cada ferramenta. O assistente do guia de sinais
  (`src/module/assistant/`, `docs/adr/011-assistente-com-agno.md`) segue isso com `tool_call_limit`, um
  teto de pedidos ao modelo no transporte HTTP, host fixo e a telemetria do framework desligada.
- O assistente recebe texto livre, por isso tem camadas antes do modelo, na ordem:
  - checagens locais de dados pessoais (CPF, telefone e e-mail) e de frases de injeção, antes de qualquer
    rede;
  - o classificador local de injeção (Llama Prompt Guard 2, conferido por SHA-256 e obrigatório em
    produção);
  - a moderação da OpenAI.
- Quando uma camada barra a pergunta, o modelo não é chamado; quando falha, a pergunta é recusada (falha
  fechada, fora dos `pre_hooks` do Agno, que seguem a execução quando um hook dá erro).
- O assistente nunca recebe conteúdo da conversa nem histórico, e cada sinal da resposta é conferido no
  servidor. Detalhes em `docs/assistente.md`.
- Conjunto de avaliação versionado, rodado a cada troca de modelo ou de prompt.
- Toda chamada de LLM tem timeout, limite de tokens e teto de gasto por usuário.
- Conta e chave de LLM de desenvolvimento separadas das de produção, com limite de gasto configurado
  no provedor.
- Nunca enviar segredos, IDs internos ou dados de outros usuários ao LLM.
- Enviar dados ao provedor de LLM é transferência internacional de dados (LGPD, art. 33): a política
  de privacidade cita o provedor, e a retenção de dados dele é conferida antes de produção.
- A transcrição por API (`TRANSCRIPTION_PROVIDER=groq`) também é transferência internacional: só é
  ligada com a política de privacidade citando o provedor e a retenção dele conferida. Vai só o trecho
  com fala, em WAV sem metadados, para um endereço fixo no código, sem seguir redirecionamento.
- Tokens do LiveKit gerados só no servidor, com expiração curta e acesso a uma sala só.

## Machine learning
- `torch.load` só com `weights_only=True`, ou pesos em `safetensors`.
- Checksum dos datasets, conferido antes do treino.
- Uploads validados por magic bytes, tamanho e duração, nunca só pela extensão.
- Contribuições de sinais ao dataset passam por revisão antes de entrar no treino (anti envenenamento).
- Do rosto, só os 52 blendshapes do MediaPipe, os 3 ângulos da pose da cabeça (guinada, arfagem e
  rolagem) e o indicador de rosto detectado, como dado derivado. Da matriz de transformação do rosto, só
  saem os 3 ângulos: a matriz e a translação não são guardadas. Nunca a malha de 478 pontos, nem imagem
  do rosto, nem embedding que identifique a pessoa.
- Blendshapes e ângulos da cabeça nunca vão para logs nem para o LLM.
- Pesos de modelo no navegador (classificar no aparelho, `docs/machine-learning.md`) só de modelo sem
  dado de usuário e com todas as licenças das fontes numa lista fechada (`LICENCAS_REDISTRIBUIVEIS` em
  `src/module/signs/pesos_web.py`); entregues só com login e rate limit próprio, sem cache, e lidos no
  worker por um leitor estrito (formato, versões, dimensões com teto, tamanho exato e valores finitos).
- Extração dos sinais no servidor (WebSocket `/signs/ao-vivo`, `docs/balanceamento.md`) só quando o
  aparelho não dá conta e a pessoa não desligou "Usar o servidor quando o aparelho estiver lento", com o
  aviso fixo junto dessa opção, visível com a câmera ligada. O quadro vai reduzido (até 640 px de lado), em JPEG, pela
  mesma origem; o servidor confere login, origem, uma conexão por pessoa, sessões por processo
  (`SIGNS_LIVE_MAX_SESSIONS`), quadros por segundo, tempo ocioso e duração, mensagem de até 64 KB (também
  no uvicorn) e o JPEG antes de decodificar (mágico, marcadores e dimensões declaradas, contra bomba de
  descompressão). O quadro existe só na memória, na thread da sessão, e nunca vai para disco, banco ou
  log; volta só com os números do quadro, conferidos pelo worker antes de usar.
- Cada fonte de dados tem a licença registrada (`training/src/treino/fontes.py`), e cada modelo
  registra no `modelo.json` as fontes e as licenças usadas. Pesos treinados com fonte NC levam aviso de
  uso não comercial e não são publicados sem a análise da licença.

## Armazenamento de objetos
Ainda não implementado: entra com a coleta de sinais (`docs/limitations.md`). Regras fixadas antes:
- Buckets privados, um por finalidade, sem acesso público.
- Um token por bucket, com a permissão mínima. Nenhum token de administração no servidor.
- Upload sempre pela API, que valida tudo antes de gravar. O navegador nunca recebe credencial nem URL
  de escrita.
- Nomes dos objetos gerados no servidor. Nada vindo do usuário entra na chave.
- URLs assinadas só para `GET`, de um objeto, com validade de até 5 minutos.
- Dados criptografados do nosso lado antes de enviar, com chaves nossas.
- Retenção definida para cada bucket.
- Áudio e vídeo bruto nunca são armazenados.
- Armazenar fora do Brasil é transferência internacional de dados (LGPD, art. 33).

## Segredos
- Segredos só no `.env`, que nunca é commitado. O `.env.example` tem só os nomes das variáveis.
- Todas as variáveis obrigatórias são validadas no startup em `core/config.py`. Sem elas a API não sobe.
- Nunca colocar segredos em código, logs ou commits. O pre-commit com gitleaks bloqueia commits com segredos.
- Em produção, segredos via Docker secrets, com rotação periódica.

## Cadeia de suprimentos
- Python: `uv.lock` com hashes; `pip-audit` no CI.
- Front: `npm ci --ignore-scripts`, e o `frontend/.npmrc` com `ignore-scripts=true`.
- Lockfile do front só com pacotes do registro oficial e `integrity` sha512, conferido no CI.
- `npm audit signatures` no CI.
- `npm audit` de produção com zero alertas. No desenvolvimento, só alertas de uma allowlist em que cada
  entrada vence em até 30 dias.
- Versões novas só depois de duas semanas publicadas, menos as correções de segurança.
- Actions do GitHub fixadas por SHA de commit.
- Node e Python fixados (`.node-version` e `.python-version`). Imagens Docker por tag e digest.

## Logs
- Logs sem dados pessoais, tokens ou conteúdo de conversas.

## LGPD
- Consentimento registrado antes de gravar voz ou imagem.
- Usuários menores de idade exigem o consentimento de um dos pais ou responsável.
- Salvar landmarks em vez de vídeo bruto.
- A imagem da câmera só sai do aparelho para a extração no servidor (seção Machine learning): processada
  na memória e descartada a cada quadro, sem gravação. A política de privacidade e os termos dizem isso.
- No navegador, nada do rosto do usuário é guardado: os blendshapes e os ângulos da cabeça vão para o
  classificador e são descartados, como os landmarks das mãos.
- O consentimento do dataset próprio (webcam e contribuições) cita a expressão facial, além das mãos e
  do corpo.
- Prazo de retenção definido (`DATA_RETENTION_DAYS`), com remoção automática dos dados vencidos.
- Rota para o usuário apagar os próprios dados.
- Log de auditoria de acesso e alteração de dados pessoais.

## Infraestrutura
- Containers Docker rodam como usuário não-root, sem segredos na imagem.
- Banco e Redis fora da internet, acessíveis só pela rede interna.
- Só ficam abertas a porta 443 e as portas UDP do LiveKit.

## Deploy e borda
Cadeia de produção: Cloudflare → nginx → API.
- O nginx não acrescenta nem sobrescreve headers: todos saem da API.
- O Cloudflare nunca guarda em cache HTML nem respostas da API. Só `/assets/` com hash no nome.
- Rocket Loader, Email Obfuscation, Web Analytics e Zaraz desligados (eles reescrevem scripts e HTML e
  quebram o CSP).
- IP real: o nginx só aceita `CF-Connecting-IP` vindo das faixas de IP do Cloudflare. O uvicorn confia
  só no IP do nginx (`FORWARDED_ALLOW_IPS`).
- O firewall da origem só aceita HTTP(S) vindo do Cloudflare. As portas UDP do LiveKit ficam abertas
  direto, sem passar pelo Cloudflare.
- O Cloudflare aparece como operador de dados na política de privacidade.

## Produção
- `/docs` e `/redoc` desligados ou protegidos por autenticação. No desenvolvimento, o `/docs` carrega o
  Swagger UI de um CDN, com CSP e nonce; isso nunca vale em produção.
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
- `tests/test_security_doc.py` confere que este documento e o código continuam batendo.

## Checklists de referência
- [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/), nível 2: meta de verificação para a API e o front-end.
- [OWASP Top 10 for LLM Applications](https://genai.owasp.org/llm-top-10/): riscos da camada de IA (prompt injection, saída insegura, envenenamento de dados, gasto sem limite).

## Pendências conhecidas
Regras acima que ainda não são cumpridas, com a etapa em que cada uma entra (ver `docs/limitations.md`,
"Antes de produção"). Quando uma for feita, sai desta lista.
- **trivy nas imagens Docker:** no deploy, junto com a imagem da API.
- **Retenção dos dados do dataset:** com a coleta de sinais (dataset), na mesma agenda de `src/db/retention.py`. Sessões,
  tokens de uso único e chamadas já são apagados por ela.
- **Alertas de picos de 401/403 e de gasto com LLM:** no deploy.
- **Documento de resposta a vazamento de chave** (`docs/resposta-vazamento.md`): no deploy. A
  regra está em "Processo e monitoramento", mas o documento ainda não existe.
- **LiveKit Cloud no desenvolvimento** (`docs/architecture.md`): o vídeo da chamada passa por servidor
  fora do Brasil (LGPD, art. 33), só com contas de teste. No deploy: servidor LiveKit próprio
  ou o LiveKit citado como operador na política de privacidade, com a transferência avaliada.
- **As seções Infraestrutura, Produção e Deploy e borda valem a partir do deploy.** Antes
  disso, o projeto roda só em desenvolvimento.
