# 010. Respostas de auth em tempo mínimo fixo

**Status:** aceita (2026-11-18).

## Contexto
Cadastro, login e "esqueci a senha" já devolviam a mesma mensagem, exista ou não o e-mail. O tempo, não:
- no cadastro, o caminho de e-mail novo fazia mais trabalho (cerca de 10 ms a mais);
- no "esqueci a senha", o e-mail inexistente respondia só com a consulta.

O tempo revela se a conta existe.

## Opções
1. Igualar o trabalho dos dois caminhos: frágil, porque qualquer mudança futura reabre a diferença.
2. **Responder sempre depois de um tempo mínimo fixo**, maior que o caminho mais lento.

## Decisão
- Opção 2 no cadastro e no "esqueci a senha".
  - Um gerenciador de contexto (`src/util/timing.py`) espera, com `asyncio.sleep`, o que faltar até
    `AUTH_MIN_RESPONSE_MS` (400 ms).
  - Vale também quando o bloco levanta erro.
  - Não segura conexão do banco.
- O login continua fazendo o mesmo trabalho nos dois casos (Argon2 contra um hash fictício).
- Erros que não dependem do e-mail (política de senha, rate limit) respondem na hora.

## Medidas (12 rodadas intercaladas)
- Cadastro: novo × existente, cerca de 313 ms nos dois (diferença menor que 1 ms).
- Esqueci a senha: cerca de 313 ms × 314 ms.
- Login: inexistente × senha errada, cerca de 115 ms nos dois.

## Consequências
- Cadastro e "esqueci a senha" levam cerca de 400 ms. São rotas raras e com rate limit, e a espera não usa
  CPU.
- Se o caminho real passar do mínimo, um log de aviso sem dado pessoal registra o tempo, para ajustar.
