"""auth inicial: tabelas, RLS (com FORCE), grants por coluna e funções SECURITY DEFINER.

Revision ID: a2fd55e1b337
Revises:
Create Date: 2026-11-06 23:51:22.353243

Ver docs/architecture.md. Roda só com o usuário dono (sinalume_owner, DATABASE_MIGRATION_URL).
Todo o SQL abaixo é texto fixo: nenhuma entrada externa é interpolada.

Papéis do banco:
- sinalume_owner: dono das tabelas e das funções. Com FORCE RLS, também passa pelas políticas;
  por isso tem uma política própria `TO sinalume_owner` (migrações, scripts e funções DEFINER).
- sinalume_app: a API. Só as políticas `TO sinalume_app` (filtradas por app.user_id) e só os
  grants por coluna daqui. Sem grant de UPDATE em users.role e sem grant de INSERT nessa coluna.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a2fd55e1b337"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)

# --- Função de contexto (invoker): usada pelas políticas -----------------------------------------

CONTEXT_FUNCTION = [
    """
    CREATE FUNCTION public.app_current_user_id() RETURNS uuid
    LANGUAGE sql STABLE
    SET search_path = pg_catalog, pg_temp
    AS $$ SELECT nullif(pg_catalog.current_setting('app.user_id', true), '')::uuid $$
    """,
    "REVOKE ALL ON FUNCTION public.app_current_user_id() FROM PUBLIC",
    "GRANT EXECUTE ON FUNCTION public.app_current_user_id() TO sinalume_app",
]

# --- RLS ------------------------------------------------------------------------------------------

RLS = [
    # users: a API vê e altera só a própria linha; INSERT só com role = 'USER'; sem DELETE.
    "ALTER TABLE public.users ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.users FORCE ROW LEVEL SECURITY",
    "CREATE POLICY users_owner_all ON public.users FOR ALL TO sinalume_owner USING (true) WITH CHECK (true)",
    "CREATE POLICY users_app_select ON public.users FOR SELECT TO sinalume_app"
    " USING (id = public.app_current_user_id())",
    "CREATE POLICY users_app_insert ON public.users FOR INSERT TO sinalume_app"
    " WITH CHECK (id = public.app_current_user_id() AND role = 'USER')",
    "CREATE POLICY users_app_update ON public.users FOR UPDATE TO sinalume_app"
    " USING (id = public.app_current_user_id()) WITH CHECK (id = public.app_current_user_id())",
    # auth_sessions
    "ALTER TABLE public.auth_sessions ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.auth_sessions FORCE ROW LEVEL SECURITY",
    "CREATE POLICY auth_sessions_owner_all ON public.auth_sessions FOR ALL TO sinalume_owner"
    " USING (true) WITH CHECK (true)",
    "CREATE POLICY auth_sessions_app_select ON public.auth_sessions FOR SELECT TO sinalume_app"
    " USING (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_sessions_app_insert ON public.auth_sessions FOR INSERT TO sinalume_app"
    " WITH CHECK (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_sessions_app_update ON public.auth_sessions FOR UPDATE TO sinalume_app"
    " USING (user_id = public.app_current_user_id()) WITH CHECK (user_id = public.app_current_user_id())",
    # auth_one_time_tokens
    "ALTER TABLE public.auth_one_time_tokens ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.auth_one_time_tokens FORCE ROW LEVEL SECURITY",
    "CREATE POLICY auth_one_time_tokens_owner_all ON public.auth_one_time_tokens FOR ALL TO sinalume_owner"
    " USING (true) WITH CHECK (true)",
    "CREATE POLICY auth_one_time_tokens_app_select ON public.auth_one_time_tokens FOR SELECT TO sinalume_app"
    " USING (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_one_time_tokens_app_insert ON public.auth_one_time_tokens FOR INSERT TO sinalume_app"
    " WITH CHECK (user_id = public.app_current_user_id())",
    "CREATE POLICY auth_one_time_tokens_app_update ON public.auth_one_time_tokens FOR UPDATE TO sinalume_app"
    " USING (user_id = public.app_current_user_id()) WITH CHECK (user_id = public.app_current_user_id())",
    # audit_events: append-only para a API (só SELECT dos próprios e INSERT com o próprio user_id).
    "ALTER TABLE public.audit_events ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.audit_events FORCE ROW LEVEL SECURITY",
    "CREATE POLICY audit_events_owner_all ON public.audit_events FOR ALL TO sinalume_owner"
    " USING (true) WITH CHECK (true)",
    "CREATE POLICY audit_events_app_select ON public.audit_events FOR SELECT TO sinalume_app"
    " USING (user_id = public.app_current_user_id())",
    "CREATE POLICY audit_events_app_insert ON public.audit_events FOR INSERT TO sinalume_app"
    " WITH CHECK (user_id = public.app_current_user_id())",
]

# --- Grants por coluna (nada de ALTER DEFAULT PRIVILEGES: tabela nova sem grant = inacessível) -----

GRANTS = [
    "REVOKE ALL ON public.users, public.auth_sessions, public.auth_one_time_tokens, public.audit_events"
    " FROM PUBLIC",
    # users: sem SELECT de email_hmac; sem INSERT/UPDATE de role (vale o default 'USER').
    "GRANT SELECT (id, email_encrypted, password_hash, role, status, email_verified_at, terms_version,"
    " terms_accepted_at, adult_declared_at, created_at, updated_at, deleted_at) ON public.users TO sinalume_app",
    "GRANT INSERT (id, email_hmac, email_encrypted, password_hash, status, terms_version, terms_accepted_at,"
    " adult_declared_at, created_at, updated_at) ON public.users TO sinalume_app",
    "GRANT UPDATE (password_hash, status, email_verified_at, updated_at, deleted_at)"
    " ON public.users TO sinalume_app",
    # auth_sessions: sem SELECT de token_hmac (a busca por token é só na função de rotação).
    "GRANT SELECT (id, user_id, family_id, parent_id, expires_at, used_at, last_used_at, revoked_at,"
    " revoke_reason, device_label, created_at, updated_at, deleted_at) ON public.auth_sessions TO sinalume_app",
    "GRANT INSERT (id, user_id, family_id, parent_id, token_hmac, expires_at, last_used_at, device_label,"
    " created_at, updated_at) ON public.auth_sessions TO sinalume_app",
    "GRANT UPDATE (revoked_at, revoke_reason, last_used_at, updated_at) ON public.auth_sessions TO sinalume_app",
    # auth_one_time_tokens: sem SELECT de token_hmac (o consumo é só na função).
    "GRANT SELECT (id, user_id, purpose, expires_at, used_at, created_at, updated_at, deleted_at)"
    " ON public.auth_one_time_tokens TO sinalume_app",
    "GRANT INSERT (id, user_id, purpose, token_hmac, expires_at, created_at, updated_at)"
    " ON public.auth_one_time_tokens TO sinalume_app",
    "GRANT UPDATE (used_at, updated_at) ON public.auth_one_time_tokens TO sinalume_app",
    # audit_events: sem UPDATE nem DELETE.
    "GRANT SELECT (id, user_id, action, created_at) ON public.audit_events TO sinalume_app",
    "GRANT INSERT (id, user_id, action, request_id, ip_hmac, created_at) ON public.audit_events TO sinalume_app",
]

# --- Funções SECURITY DEFINER (rodam como sinalume_owner; escopo mínimo; search_path fixo) ---------

DEFINER_FUNCTIONS = [
    # Login, cadastro e "esqueci a senha": achar a conta pelo HMAC do e-mail, sem contexto de usuário.
    """
    CREATE FUNCTION public.auth_lookup_by_email(p_email_hmac bytea)
    RETURNS TABLE (user_id uuid, password_hash text, status text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
        SELECT u.id, u.password_hash, u.status::text
        FROM public.users AS u
        WHERE u.email_hmac = p_email_hmac AND u.deleted_at IS NULL
    $$
    """,
    # Rotação atômica do refresh. O FOR UPDATE serializa chamadas concorrentes com o mesmo token:
    # a segunda vê used_at preenchido, trata como reuso e revoga a família inteira.
    """
    CREATE FUNCTION public.auth_rotate_refresh(
        p_token_hmac bytea, p_new_token_hmac bytea, p_new_expires_at timestamptz)
    RETURNS TABLE (outcome text, user_id uuid, session_id uuid, family_id uuid, role text)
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
            RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text;
            RETURN;
        END IF;

        IF s.used_at IS NOT NULL THEN
            UPDATE public.auth_sessions AS a
               SET revoked_at = pg_catalog.now(), revoke_reason = 'reuse_detected', updated_at = pg_catalog.now()
             WHERE a.family_id = s.family_id AND a.revoked_at IS NULL;
            RETURN QUERY SELECT 'reuse'::text, s.user_id, NULL::uuid, s.family_id, NULL::text;
            RETURN;
        END IF;

        IF s.revoked_at IS NOT NULL OR s.expires_at <= pg_catalog.now() THEN
            RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text;
            RETURN;
        END IF;

        SELECT * INTO u FROM public.users AS x WHERE x.id = s.user_id;
        IF NOT FOUND OR u.status <> 'ACTIVE' OR u.deleted_at IS NOT NULL THEN
            RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text;
            RETURN;
        END IF;

        UPDATE public.auth_sessions AS a
           SET used_at = pg_catalog.now(), last_used_at = pg_catalog.now(), updated_at = pg_catalog.now()
         WHERE a.id = s.id;
        INSERT INTO public.auth_sessions
            (id, user_id, family_id, parent_id, token_hmac, expires_at, last_used_at, device_label,
             created_at, updated_at)
        VALUES
            (new_id, s.user_id, s.family_id, s.id, p_new_token_hmac, p_new_expires_at, pg_catalog.now(),
             s.device_label, pg_catalog.now(), pg_catalog.now());

        RETURN QUERY SELECT 'ok'::text, s.user_id, new_id, s.family_id, u.role::text;
    END
    $$
    """,
    # Consome um token de uso único (reset de senha ou verificação de e-mail). Devolve o user_id,
    # ou NULL se o token não existe, já foi usado, expirou ou a conta foi excluída.
    """
    CREATE FUNCTION public.auth_consume_token(p_token_hmac bytea, p_purpose text)
    RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    DECLARE
        v_user uuid;
    BEGIN
        IF p_purpose NOT IN ('RESET_PASSWORD', 'VERIFY_EMAIL') THEN
            RAISE EXCEPTION 'propósito inválido';
        END IF;
        UPDATE public.auth_one_time_tokens AS t
           SET used_at = pg_catalog.now(), updated_at = pg_catalog.now()
         WHERE t.token_hmac = p_token_hmac
           AND t.purpose = p_purpose
           AND t.used_at IS NULL
           AND t.expires_at > pg_catalog.now()
           AND EXISTS (SELECT 1 FROM public.users AS u WHERE u.id = t.user_id AND u.deleted_at IS NULL)
        RETURNING t.user_id INTO v_user;
        RETURN v_user;
    END
    $$
    """,
    # Eventos de auditoria sem usuário autenticado no contexto. Lista fechada de ações.
    """
    CREATE FUNCTION public.auth_record_event(
        p_user_id uuid, p_action text, p_request_id text, p_ip_hmac bytea)
    RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    BEGIN
        IF p_action NOT IN ('login_failed', 'register_existing_email', 'refresh_reuse_detected',
                            'refresh_invalid', 'password_reset_requested', 'email_verified') THEN
            RAISE EXCEPTION 'ação de auditoria não permitida';
        END IF;
        IF p_request_id IS NOT NULL AND pg_catalog.length(p_request_id) > 64 THEN
            RAISE EXCEPTION 'request_id grande demais';
        END IF;
        INSERT INTO public.audit_events (id, user_id, action, request_id, ip_hmac, created_at)
        VALUES (pg_catalog.gen_random_uuid(), p_user_id, p_action, p_request_id, p_ip_hmac, pg_catalog.now());
    END
    $$
    """,
]

FUNCTION_SIGNATURES = [
    "public.auth_lookup_by_email(bytea)",
    "public.auth_rotate_refresh(bytea, bytea, timestamptz)",
    "public.auth_consume_token(bytea, text)",
    "public.auth_record_event(uuid, text, text, bytea)",
]

FUNCTION_GRANTS = [
    stmt
    for signature in FUNCTION_SIGNATURES
    for stmt in (
        f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION {signature} TO sinalume_app",
    )
]


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("email_hmac", sa.LargeBinary(), nullable=False),
        sa.Column("email_encrypted", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "role",
            sa.Enum("USER", "REVIEWER", "ADMIN", name="user_role", native_enum=False, create_constraint=True),
            server_default=sa.text("'USER'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING_VERIFICATION", "ACTIVE", "DISABLED",
                name="user_status", native_enum=False, create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("email_verified_at", TS, nullable=True),
        sa.Column("terms_version", sa.String(length=32), nullable=False),
        sa.Column("terms_accepted_at", TS, nullable=False),
        sa.Column("adult_declared_at", TS, nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.CheckConstraint("octet_length(email_hmac) = 32", name=op.f("ck_users_email_hmac_len")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email_hmac", name=op.f("uq_users_email_hmac")),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("ip_hmac", sa.LargeBinary(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_audit_events_user_id"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index("ix_audit_events_user_id", "audit_events", ["user_id"], unique=False)
    op.create_table(
        "auth_one_time_tokens",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "purpose",
            sa.Enum(
                "RESET_PASSWORD", "VERIFY_EMAIL", name="token_purpose", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("token_hmac", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("used_at", TS, nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.CheckConstraint(
            "octet_length(token_hmac) = 32", name=op.f("ck_auth_one_time_tokens_token_hmac_len")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_auth_one_time_tokens_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_one_time_tokens")),
        sa.UniqueConstraint("token_hmac", name=op.f("uq_auth_one_time_tokens_token_hmac")),
    )
    op.create_index(
        "ix_auth_one_time_tokens_user_purpose", "auth_one_time_tokens", ["user_id", "purpose"], unique=False
    )
    op.create_table(
        "auth_sessions",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("family_id", sa.UUID(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("token_hmac", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("used_at", TS, nullable=True),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column(
            "revoke_reason",
            sa.Enum(
                "logout", "reuse_detected", "password_changed", "account_deleted", "role_changed", "admin",
                name="revoke_reason", native_enum=False, create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("device_label", sa.String(length=64), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.CheckConstraint("octet_length(token_hmac) = 32", name=op.f("ck_auth_sessions_token_hmac_len")),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["auth_sessions.id"], name=op.f("fk_auth_sessions_parent_id"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_auth_sessions_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
        sa.UniqueConstraint("token_hmac", name=op.f("uq_auth_sessions_token_hmac")),
    )
    op.create_index("ix_auth_sessions_family_id", "auth_sessions", ["family_id"], unique=False)
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"], unique=False)

    for statement in CONTEXT_FUNCTION + RLS + GRANTS + DEFINER_FUNCTIONS + FUNCTION_GRANTS:
        op.execute(statement)


def downgrade() -> None:
    for signature in reversed(FUNCTION_SIGNATURES):
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_family_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_index("ix_auth_one_time_tokens_user_purpose", table_name="auth_one_time_tokens")
    op.drop_table("auth_one_time_tokens")
    op.drop_index("ix_audit_events_user_id", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_table("users")
    op.execute("DROP FUNCTION IF EXISTS public.app_current_user_id()")
