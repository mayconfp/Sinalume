# 004. Avatar do VLibras numa origem isolada, com os sinais servidos por nós

**Status:** aceita (2026-11-06). Termos do VLibras conferidos de novo em 2026-12-05.

## Contexto
O VLibras (LAViD/UFPB) tem o avatar de Libras mais completo disponível. Existem estes componentes:
- o widget oficial (LGPL-3.0), que manda o texto inteiro ao servidor de tradução do VLibras;
- o `vlibras-player-webjs` (LGPL-3.0), que aceita glosa pronta (`play(glosa)`) e é um build Unity WebGL de
  2018;
- os sinais (bundles de animação, GPL-3.0), baixados um a um do servidor do VLibras, que vê quais sinais,
  em que ordem, o IP e o horário.

O build Unity chama os próprios callbacks por `eval`. Sem `'unsafe-eval'` no CSP, o avatar não funciona.

## Opções
| | Widget oficial | Player + nossa glosa | Player + sinais pelo nosso servidor |
| --- | --- | --- | --- |
| Enviado a terceiros | transcrição inteira | sinais e IP de cada usuário | nada (sinais servidos por nós) |
| Usa o nosso `gloss/` | não | sim | sim |

## Decisão
- O player recebe só glosa; `translate(texto)` nunca é chamado.
- Os 23.397 sinais oficiais são baixados uma vez, conferidos por SHA-256 e servidos pelo nosso servidor.
- O player roda numa **origem separada** (`backend/src/player_server/`):
  - num iframe com `sandbox`, `allow=""` e `referrerpolicy="no-referrer"`;
  - sem os cookies do app;
  - com `frame-ancestors` restrito ao app.
- `'unsafe-eval'` é liberado **só** no CSP dessa origem. O CSP do app e o da API continuam sem `unsafe-*`.
- App e player falam só por `postMessage`, com `targetOrigin` explícito e a origem, a janela e o formato
  conferidos dos dois lados. A glosa é validada pelo alfabeto antes de tocar.

## Consequências
- O servidor do VLibras não recebe nada de quem usa o app.
- A exceção do `eval` fica contida numa origem sem dados nem cookies.
  - Plano de saída: se o player deixar de precisar de `eval`, a diretiva sai.
  - A longo prazo, avaliar um fork que troque o `eval` por uma lista fechada de callbacks.
- **Licenças:** os sinais são GPL-3.0. Distribuí-los junto com o Sinalume pode exigir uma licença
  compatível, e por isso a licença do projeto ainda está em aberto.
- **Termos de Uso do VLibras** (27/08/2026, cópia datada em [docs/referencias/](../referencias/)):
  - as traduções automáticas não são autorizadas em atividades educacionais, audiências, atos oficiais e
    produções audiovisuais; o app mostra um aviso fixo onde a tradução aparece;
  - uso comercial ou publicitário da marca e dos avatares depende de autorização prévia e expressa.
