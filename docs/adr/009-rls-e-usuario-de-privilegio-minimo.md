# 009. RLS no PostgreSQL com usuário de privilégio mínimo

**Status:** aceita (2026-11-06).

## Contexto
A API guarda dados por usuário (conta, sessões, MFA, chamadas). Um bug de autorização na API não pode
bastar para expor dados de outra pessoa.

## Opções
1. Só checagem na aplicação.
2. **Checagem na aplicação mais RLS no banco**, com a API conectando por um papel que não consegue
   contornar o RLS.

## Decisão
Opção 2.
- **Papéis:**
  - `sinalume_owner`: dono das tabelas, usado só pelas migrações e scripts de operação;
  - `sinalume_app`: a API, sem superusuário, sem `BYPASSRLS` e sem ser dono de nada.
- **Grants explícitos** por tabela, sem `ALTER DEFAULT PRIVILEGES`: tabela nova sem grant fica
  inacessível (fail-closed).
- **RLS com `FORCE ROW LEVEL SECURITY`.**
  - O usuário atual vai por `set_config('app.user_id', :uid, true)`, que vale só na transação, sem montar
    SQL com o valor.
  - Sem contexto, nenhuma linha passa.
- **Operações sem usuário no contexto** (login, refresh, reset, verificação de e-mail) passam por funções
  `SECURITY DEFINER` de escopo mínimo, com `search_path` fixo e `EXECUTE` só para a API. A rotação do
  refresh é atômica no banco, o que fecha a corrida de dois refresh simultâneos.
- **Políticas criadas por papel.** As de usuário valem só para a API; o dono tem uma política própria, para
  as funções, os scripts e a retenção.

## Consequências
- Mesmo com um bug na API, o banco não devolve linhas de outro usuário.
- O cadastro só consegue inserir a própria linha e com o papel `USER`. Papéis administrativos só por script,
  sem rota HTTP.
- Testes conferem a ausência de herança de papel e o isolamento entre usuários.
