#!/bin/sh
# Roda uma vez, no primeiro start do volume, como superusuário (único uso dele).
# Senhas vêm do ambiente via \getenv do psql: nada escrito aqui nem em argumentos de processo.
#
# Limites do sinalume_app (usuário da API):
# - timeouts curtos: uma query travada ou uma transação esquecida aberta não seguram
#   conexões nem locks (o RLS depende de transações curtas com SET LOCAL);
# - CONNECTION LIMIT = API_WORKERS x (DB_POOL_SIZE + DB_MAX_OVERFLOW) + margem pequena,
#   calculado no .env (POSTGRES_APP_CONNECTION_LIMIT) e conferido por teste.
set -eu

case "${POSTGRES_APP_CONNECTION_LIMIT:-}" in
  ''|*[!0-9]*) echo "POSTGRES_APP_CONNECTION_LIMIT precisa ser um inteiro positivo" >&2; exit 1 ;;
esac

psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv owner_pw POSTGRES_MIGRATION_PASSWORD
\getenv app_pw POSTGRES_APP_PASSWORD
\getenv app_conn_limit POSTGRES_APP_CONNECTION_LIMIT

-- Dono do schema (Alembic e scripts de operação) e usuário da API, ambos sem privilégios especiais.
CREATE ROLE sinalume_owner LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT
  PASSWORD :'owner_pw';
CREATE ROLE sinalume_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT
  CONNECTION LIMIT :app_conn_limit
  PASSWORD :'app_pw';

ALTER ROLE sinalume_app SET statement_timeout = '15s';
ALTER ROLE sinalume_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE sinalume_app SET lock_timeout = '5s';

CREATE DATABASE sinalume OWNER sinalume_owner;
CREATE DATABASE sinalume_test OWNER sinalume_owner;

REVOKE ALL ON DATABASE sinalume, sinalume_test FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE sinalume, sinalume_test TO sinalume_owner;
GRANT CONNECT ON DATABASE sinalume, sinalume_test TO sinalume_app;

\connect sinalume
ALTER SCHEMA public OWNER TO sinalume_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO sinalume_app;

\connect sinalume_test
ALTER SCHEMA public OWNER TO sinalume_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO sinalume_app;
SQL
