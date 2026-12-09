# Decisões de arquitetura (ADR)

Cada arquivo registra uma decisão: o contexto, as opções consideradas, o que foi medido, a decisão e as
consequências. Uma decisão nova que substitui outra ganha um número novo e aponta para a anterior.

| # | Decisão | Data |
| --- | --- | --- |
| [001](001-aparelho-primeiro-servidor-de-reserva.md) | Reconhecimento no aparelho, com o servidor de reserva | 2026-12-05 |
| [002](002-modelo-de-reconhecimento.md) | Duas GRU sobre landmarks, com o rosto só derivado e fusão 0,3 | 2026-11-29 |
| [003](003-llm-so-de-glosa-para-frase.md) | LLM só de glosa para frase, fora do laço de tempo real | 2026-11-18 |
| [004](004-avatar-vlibras-em-origem-isolada.md) | Avatar do VLibras numa origem isolada, com os sinais servidos por nós | 2026-11-06 |
| [005](005-python-3-12.md) | Backend em Python 3.12 | 2026-11-06 |
| [006](006-glosa-por-regras.md) | Glosa por regras como padrão, modo neural opcional | 2026-11-06 |
| [007](007-transcricao-whisper.md) | Whisper large-v3-turbo local, com a API como opção | 2026-12-04 |
| [008](008-rate-limit-asgi-no-redis.md) | Rate limit por middleware ASGI próprio, no Redis | 2026-11-06 |
| [009](009-rls-e-usuario-de-privilegio-minimo.md) | RLS no PostgreSQL com usuário de privilégio mínimo | 2026-11-06 |
| [010](010-respostas-de-auth-em-tempo-constante.md) | Respostas de auth em tempo mínimo fixo | 2026-11-18 |
| [011](011-assistente-com-agno.md) | Assistente do guia de sinais com Agno, ao lado da tradução | 2026-12-09 |
