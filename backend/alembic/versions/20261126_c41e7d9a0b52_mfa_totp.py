"""MFA (TOTP): auth_mfa, auth_mfa_recovery_codes, auth_sessions.mfa_at e rotação do refresh com `mfa`.

Revision ID: c41e7d9a0b52
Revises: a2fd55e1b337
Create Date: 2026-11-26

Ver docs/architecture.md. Mesmo padrão da primeira migração: RLS com FORCE, políticas por papel, grants
por coluna e funções SECURITY DEFINER com search_path fixo. Todo o SQL é texto fixo.
"""

import importlib.util
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision: str = "c41e7d9a0b52"
down_revision: str | Sequence[str] | None = "a2fd55e1b337"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)

REVOKE_REASONS_OLD = ("logout", "reuse_detected", "password_changed", "account_deleted", "role_changed", "admin")
REVOKE_REASONS_NEW = (*REVOKE_REASONS_OLD, "mfa_changed")

RLS = [
    "ALTER TABLE public.auth_mfa ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.auth_mfa FORCE ROW LEVEL SECURITY",
    "CREATE POLICY auth_mfa_owner_all ON public.auth_mfa FOR ALL TO sinalume_owner USING (true) WITH CHECK (true)",
    "CREATE POLICY auth_mfa_app_select ON public.auth_mfa FOR SELECT TO sinalume_app"
    " USING (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_mfa_app_insert ON public.auth_mfa FOR INSERT TO sinalume_app"
    " WITH CHECK (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_mfa_app_update ON public.auth_mfa FOR UPDATE TO sinalume_app"
    " USING (user_id = public.app_current_user_id()) WITH CHECK (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_mfa_app_delete ON public.auth_mfa FOR DELETE TO sinalume_app"
    " USING (user_id = public.app_current_user_id())",
    "ALTER TABLE public.auth_mfa_recovery_codes ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.auth_mfa_recovery_codes FORCE ROW LEVEL SECURITY",
    "CREATE POLICY auth_mfa_recovery_codes_owner_all ON public.auth_mfa_recovery_codes FOR ALL TO sinalume_owner"
    " USING (true) WITH CHECK (true)",
    "CREATE POLICY auth_mfa_recovery_codes_app_select ON public.auth_mfa_recovery_codes FOR SELECT TO sinalume_app"
    " USING (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_mfa_recovery_codes_app_insert ON public.auth_mfa_recovery_codes FOR INSERT TO sinalume_app"
    " WITH CHECK (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_mfa_recovery_codes_app_delete ON public.auth_mfa_recovery_codes FOR DELETE TO sinalume_app"
    " USING (user_id = public.app_current_user_id())",
]

GRANTS = [
    "REVOKE ALL ON public.auth_mfa, public.auth_mfa_recovery_codes FROM PUBLIC",
    "GRANT SELECT (id, user_id, secret_encrypted, enabled_at, last_step, created_at, updated_at, deleted_at)"
    " ON public.auth_mfa TO sinalume_app",
    "GRANT INSERT (id, user_id, secret_encrypted, created_at, updated_at) ON public.auth_mfa TO sinalume_app",
    "GRANT UPDATE (secret_encrypted, enabled_at, last_step, updated_at) ON public.auth_mfa TO sinalume_app",
    "GRANT DELETE ON public.auth_mfa TO sinalume_app",
    # Códigos de recuperação: sem SELECT de code_hmac e sem UPDATE (o consumo é só pela função).
    "GRANT SELECT (id, user_id, used_at, created_at, updated_at, deleted_at)"
    " ON public.auth_mfa_recovery_codes TO sinalume_app",
    "GRANT INSERT (id, user_id, code_hmac, created_at, updated_at) ON public.auth_mfa_recovery_codes TO sinalume_app",
    "GRANT DELETE ON public.auth_mfa_recovery_codes TO sinalume_app",
    # auth_sessions.mfa_at: lida na listagem e gravada no INSERT do login com segundo fator.
    "GRANT SELECT (mfa_at) ON public.auth_sessions TO sinalume_app",
    "GRANT INSERT (mfa_at) ON public.auth_sessions TO sinalume_app",
]

ROTATE_SIGNATURE = "public.auth_rotate_refresh(bytea, bytea, timestamptz)"

# Igual à da primeira migração, mais a coluna `mfa`: o filho herda o mfa_at do token girado.
ROTATE_REFRESH_WITH_MFA = """
    CREATE FUNCTION public.auth_rotate_refresh(
        p_token_hmac bytea, p_new_token_hmac bytea, p_new_expires_at timestamptz)
    RETURNS TABLE (outcome text, user_id uuid, session_id uuid, family_id uuid, role text, mfa boolean)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    #variable_conflict use_column
    DECLARE
        s public.auth_sessions%ROWTYPE;
        u public.users%ROWTYPE;
        new_id uuid := pg_catalog.gen_random_uuid();
    BEGIN
        IF p_new_expires_at > pg_catalog.now() + interval '30 days' THEN
            RAISE EXCEPTION 'validade do refresh acima do permitido';
        END IF;

        SELECT * INTO s FROM public.auth_sessions AS a WHERE a.token_hmac = p_token_hmac FOR UPDATE;
        IF NOT FOUND THEN
            RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, NULL::boolean;
            RETURN;
        END IF;

        IF s.used_at IS NOT NULL THEN
            UPDATE public.auth_sessions AS a
               SET revoked_at = pg_catalog.now(), revoke_reason = 'reuse_detected', updated_at = pg_catalog.now()
             WHERE a.family_id = s.family_id AND a.revoked_at IS NULL;
            RETURN QUERY SELECT 'reuse'::text, s.user_id, NULL::uuid, s.family_id, NULL::text, NULL::boolean;
            RETURN;
        END IF;

        IF s.revoked_at IS NOT NULL OR s.expires_at <= pg_catalog.now() THEN
            RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, NULL::boolean;
            RETURN;
        END IF;

        SELECT * INTO u FROM public.users AS x WHERE x.id = s.user_id;
        IF NOT FOUND OR u.status <> 'ACTIVE' OR u.deleted_at IS NOT NULL THEN
            RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, NULL::boolean;
            RETURN;
        END IF;

        UPDATE public.auth_sessions AS a
           SET used_at = pg_catalog.now(), last_used_at = pg_catalog.now(), updated_at = pg_catalog.now()
         WHERE a.id = s.id;
        INSERT INTO public.auth_sessions
            (id, user_id, family_id, parent_id, token_hmac, expires_at, last_used_at, device_label, mfa_at,
             created_at, updated_at)
        VALUES
            (new_id, s.user_id, s.family_id, s.id, p_new_token_hmac, p_new_expires_at, pg_catalog.now(),
             s.device_label, s.mfa_at, pg_catalog.now(), pg_catalog.now());

        RETURN QUERY SELECT 'ok'::text, s.user_id, new_id, s.family_id, u.role::text, s.mfa_at IS NOT NULL;
    END
    $$
"""

# Consome um código de recuperação do usuário do contexto (app.user_id). A API não lê code_hmac:
# só esta função compara. Devolve true se o código existia, era do usuário e não tinha sido usado.
CONSUME_RECOVERY_CODE = """
    CREATE FUNCTION public.auth_consume_recovery_code(p_code_hmac bytea)
    RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    DECLARE
        v_user uuid := public.app_current_user_id();
        v_id uuid;
    BEGIN
        IF v_user IS NULL THEN
            RAISE EXCEPTION 'sem usuário no contexto';
        END IF;
        UPDATE public.auth_mfa_recovery_codes AS c
           SET used_at = pg_catalog.now(), updated_at = pg_catalog.now()
         WHERE c.code_hmac = p_code_hmac AND c.user_id = v_user AND c.used_at IS NULL
        RETURNING c.id INTO v_id;
        RETURN v_id IS NOT NULL;
    END
    $$
"""
CONSUME_SIGNATURE = "public.auth_consume_recovery_code(bytea)"


def _function_grants(signature: str) -> list[str]:
    return [
        f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION {signature} TO sinalume_app",
    ]


def _old_rotate_function() -> str:
    """A versão da primeira migração (para o downgrade), lida do próprio arquivo dela."""
    path = Path(__file__).with_name("20261106_a2fd55e1b337_auth_inicial.py")
    spec = importlib.util.spec_from_file_location("_auth_inicial", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return next(f for f in module.DEFINER_FUNCTIONS if "auth_rotate_refresh" in f)


def _revoke_reason_check(values: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{value}'" for value in values)  # constantes deste arquivo, nunca entrada externa
    return f"ALTER TABLE public.auth_sessions ADD CONSTRAINT ck_auth_sessions_revoke_reason CHECK (revoke_reason IN ({listed}))"


def upgrade() -> None:
    op.create_table(
        "auth_mfa",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("secret_encrypted", sa.Text(), nullable=False),
        sa.Column("enabled_at", TS, nullable=True),
        sa.Column("last_step", sa.BigInteger(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_auth_mfa_user_id"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_mfa")),
        sa.UniqueConstraint("user_id", name=op.f("uq_auth_mfa_user_id")),
    )
    op.create_table(
        "auth_mfa_recovery_codes",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("code_hmac", sa.LargeBinary(), nullable=False),
        sa.Column("used_at", TS, nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.CheckConstraint(
            "octet_length(code_hmac) = 32", name=op.f("ck_auth_mfa_recovery_codes_code_hmac_len")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_auth_mfa_recovery_codes_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_mfa_recovery_codes")),
        sa.UniqueConstraint("code_hmac", name=op.f("uq_auth_mfa_recovery_codes_code_hmac")),
    )
    op.create_index(
        "ix_auth_mfa_recovery_codes_user_id", "auth_mfa_recovery_codes", ["user_id"], unique=False
    )
    op.add_column("auth_sessions", sa.Column("mfa_at", TS, nullable=True))
    op.execute("ALTER TABLE public.auth_sessions DROP CONSTRAINT ck_auth_sessions_revoke_reason")
    op.execute(_revoke_reason_check(REVOKE_REASONS_NEW))

    # A assinatura de saída muda (coluna `mfa`): CREATE OR REPLACE não serve, é DROP + CREATE.
    op.execute(f"DROP FUNCTION {ROTATE_SIGNATURE}")
    for statement in (
        RLS
        + GRANTS
        + [ROTATE_REFRESH_WITH_MFA, CONSUME_RECOVERY_CODE]
        + _function_grants(ROTATE_SIGNATURE)
        + _function_grants(CONSUME_SIGNATURE)
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {CONSUME_SIGNATURE}")
    op.execute(f"DROP FUNCTION {ROTATE_SIGNATURE}")
    op.execute(_old_rotate_function())
    for statement in _function_grants(ROTATE_SIGNATURE):
        op.execute(statement)
    op.execute("UPDATE public.auth_sessions SET revoke_reason = 'admin' WHERE revoke_reason = 'mfa_changed'")
    op.execute("ALTER TABLE public.auth_sessions DROP CONSTRAINT ck_auth_sessions_revoke_reason")
    op.execute(_revoke_reason_check(REVOKE_REASONS_OLD))
    op.drop_column("auth_sessions", "mfa_at")
    op.drop_index("ix_auth_mfa_recovery_codes_user_id", table_name="auth_mfa_recovery_codes")
    op.drop_table("auth_mfa_recovery_codes")
    op.drop_table("auth_mfa")
