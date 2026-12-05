"""retenção: função purge_expired, que apaga só o que venceu há mais de N dias.

Revision ID: e5b8c2d4f017
Revises: d7e3a1c9f205
Create Date: 2026-12-05

Ver docs/architecture.md. Não muda nenhuma tabela: só cria a função.
- Roda como dono (SECURITY DEFINER, search_path fixo). A API continua sem DELETE nessas tabelas:
  a única remoção possível por ela é esta, com o escopo fechado aqui.
- Sessões: só famílias inteiras mortas (todas as linhas vencidas ou revogadas antes do corte).
  Assim a detecção de reuso do refresh token continua valendo enquanto a família estiver viva.
- Chamadas: as vencidas antes do corte. Participantes e convites saem junto (ON DELETE CASCADE).
- Tokens de uso único (verificação de e-mail e reset de senha): os vencidos antes do corte.
- Devolve só contagens, sem nenhum dado das linhas.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e5b8c2d4f017"
down_revision: str | Sequence[str] | None = "d7e3a1c9f205"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PURGE = """
    CREATE FUNCTION public.purge_expired(p_days integer)
    RETURNS TABLE(sessions integer, one_time_tokens integer, calls integer)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    DECLARE
        v_cutoff timestamptz;
    BEGIN
        IF p_days IS NULL OR p_days < 1 OR p_days > 3650 THEN
            RAISE EXCEPTION 'p_days fora do intervalo' USING ERRCODE = '22023';
        END IF;
        v_cutoff := pg_catalog.now() - pg_catalog.make_interval(days => p_days);

        DELETE FROM public.auth_sessions AS s
         WHERE NOT EXISTS (
            SELECT 1 FROM public.auth_sessions AS t
             WHERE t.family_id = s.family_id
               AND t.expires_at >= v_cutoff
               AND (t.revoked_at IS NULL OR t.revoked_at >= v_cutoff)
         );
        GET DIAGNOSTICS sessions = ROW_COUNT;

        DELETE FROM public.auth_one_time_tokens WHERE expires_at < v_cutoff;
        GET DIAGNOSTICS one_time_tokens = ROW_COUNT;

        DELETE FROM public.calls WHERE expires_at < v_cutoff;
        GET DIAGNOSTICS calls = ROW_COUNT;

        RETURN NEXT;
    END
    $$
"""
SIGNATURE = "public.purge_expired(integer)"


def upgrade() -> None:
    op.execute(PURGE)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO sinalume_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
