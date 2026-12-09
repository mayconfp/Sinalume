# 008. Rate limit por middleware ASGI próprio, no Redis

**Status:** aceita (2026-11-06).

## Contexto
A regra do projeto é rate limit em todas as rotas, por usuário e por IP, com armazenamento compartilhado
entre os workers. O middleware ASGI do `slowapi` quebrava respostas em streaming e chamava o Redis de forma
síncrona, bloqueando o event loop a cada requisição.

## Decisão
- `RateLimitMiddleware` próprio (`backend/src/core/rate_limit.py`):
  - ASGI puro, com a checagem do limite **antes** de chamar o app; nunca vê a resposta, então funciona com
    streaming;
  - usa só a API pública da biblioteca `limits`, assíncrona, com o `redis.asyncio` que o projeto já tem.
- **HTTP:** 429 com `Retry-After`. **WebSocket:** fecha com 1008 antes do `accept`.
- **Redis fora do ar:** fail-closed, com 503.
- **Limites por rota,** por usuário e por IP, conferidos no service pelo `RateLimiterDep`.
- O `slowapi` foi removido. Os testes usam armazenamento em memória (`ENVIRONMENT=test`).

## Consequências
- Toda requisição conta, inclusive as de quem varre rotas inexistentes.
- Os headers de segurança continuam saindo no 429 e no 503.
