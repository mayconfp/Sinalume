"""rooms: calls, call_participants e call_invites (videochamada com convite).

Revision ID: d7e3a1c9f205
Revises: c41e7d9a0b52
Create Date: 2026-12-04

Ver docs/architecture.md. Mesmo padrão das migrações do auth: RLS com FORCE, políticas por papel,
grants por coluna e funções SECURITY DEFINER com search_path fixo. Todo o SQL é texto fixo.

- Cada pessoa vê só as chamadas de que participa (ou que criou). Convites, só quem criou a chamada.
- A API nunca lê token_hmac: o aceite é só pela função rooms_accept_invite, que confere tudo numa
  transação e põe a pessoa na chamada (antes de aceitar ela ainda não enxerga a chamada).
- Os webhooks do LiveKit (sem usuário no contexto) só mexem na presença, pela rooms_webhook_event.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7e3a1c9f205"
down_revision: str | Sequence[str] | None = "c41e7d9a0b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)

# Usada pelas políticas: roda como dono (que tem política USING true), então não há recursão de RLS.
IS_PARTICIPANT = """
    CREATE FUNCTION public.rooms_is_participant(p_call_id uuid)
    RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
        SELECT EXISTS (
            SELECT 1 FROM public.call_participants AS p
            WHERE p.call_id = p_call_id AND p.user_id = public.app_current_user_id()
        )
    $$
"""
IS_PARTICIPANT_SIGNATURE = "public.rooms_is_participant(uuid)"

RLS = [
    # calls
    "ALTER TABLE public.calls ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.calls FORCE ROW LEVEL SECURITY",
    "CREATE POLICY calls_owner_all ON public.calls FOR ALL TO sinalume_owner USING (true) WITH CHECK (true)",
    "CREATE POLICY calls_app_select ON public.calls FOR SELECT TO sinalume_app"
    " USING (host_user_id = public.app_current_user_id() OR public.rooms_is_participant(id))",
    "CREATE POLICY calls_app_insert ON public.calls FOR INSERT TO sinalume_app"
    " WITH CHECK (host_user_id = public.app_current_user_id() AND ended_at IS NULL AND deleted_at IS NULL)",
    "CREATE POLICY calls_app_update ON public.calls FOR UPDATE TO sinalume_app"
    " USING (host_user_id = public.app_current_user_id()) WITH CHECK (host_user_id = public.app_current_user_id())",
    # call_participants: vê os dois lados da própria chamada; insere só a si mesmo como host da própria
    # chamada (o convidado entra só pela função); atualiza só a própria linha (sair).
    "ALTER TABLE public.call_participants ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.call_participants FORCE ROW LEVEL SECURITY",
    "CREATE POLICY call_participants_owner_all ON public.call_participants FOR ALL TO sinalume_owner"
    " USING (true) WITH CHECK (true)",
    "CREATE POLICY call_participants_app_select ON public.call_participants FOR SELECT TO sinalume_app"
    " USING (public.rooms_is_participant(call_id))",
    "CREATE POLICY call_participants_app_insert ON public.call_participants FOR INSERT TO sinalume_app"
    " WITH CHECK (user_id = public.app_current_user_id() AND role = 'host'"
    " AND joined_at IS NULL AND left_at IS NULL AND deleted_at IS NULL AND EXISTS ("
    " SELECT 1 FROM public.calls AS c WHERE c.id = call_id AND c.host_user_id = public.app_current_user_id()))",
    "CREATE POLICY call_participants_app_update ON public.call_participants FOR UPDATE TO sinalume_app"
    " USING (user_id = public.app_current_user_id()) WITH CHECK (user_id = public.app_current_user_id())",
    # call_invites: só quem criou a chamada.
    "ALTER TABLE public.call_invites ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.call_invites FORCE ROW LEVEL SECURITY",
    "CREATE POLICY call_invites_owner_all ON public.call_invites FOR ALL TO sinalume_owner"
    " USING (true) WITH CHECK (true)",
    "CREATE POLICY call_invites_app_select ON public.call_invites FOR SELECT TO sinalume_app"
    " USING (EXISTS (SELECT 1 FROM public.calls AS c"
    " WHERE c.id = call_id AND c.host_user_id = public.app_current_user_id()))",
    "CREATE POLICY call_invites_app_insert ON public.call_invites FOR INSERT TO sinalume_app"
    " WITH CHECK (used_at IS NULL AND used_by IS NULL AND revoked_at IS NULL AND deleted_at IS NULL AND EXISTS (SELECT 1 FROM public.calls AS c"
    " WHERE c.id = call_id AND c.host_user_id = public.app_current_user_id()))",
    "CREATE POLICY call_invites_app_update ON public.call_invites FOR UPDATE TO sinalume_app"
    " USING (EXISTS (SELECT 1 FROM public.calls AS c"
    " WHERE c.id = call_id AND c.host_user_id = public.app_current_user_id()))"
    " WITH CHECK (EXISTS (SELECT 1 FROM public.calls AS c"
    " WHERE c.id = call_id AND c.host_user_id = public.app_current_user_id()))",
]

GRANTS = [
    "REVOKE ALL ON public.calls, public.call_participants, public.call_invites FROM PUBLIC",
    "GRANT SELECT (id, host_user_id, livekit_room, expires_at, ended_at, created_at, updated_at, deleted_at)"
    " ON public.calls TO sinalume_app",
    # O ORM manda as colunas anuláveis no INSERT; as políticas exigem que cheguem vazias.
    "GRANT INSERT (id, host_user_id, livekit_room, expires_at, ended_at, created_at, updated_at, deleted_at)"
    " ON public.calls TO sinalume_app",
    "GRANT UPDATE (ended_at, updated_at) ON public.calls TO sinalume_app",
    "GRANT SELECT (id, call_id, user_id, role, livekit_identity, joined_at, left_at, created_at, updated_at,"
    " deleted_at) ON public.call_participants TO sinalume_app",
    "GRANT INSERT (id, call_id, user_id, role, livekit_identity, joined_at, left_at, created_at, updated_at,"
    " deleted_at) ON public.call_participants TO sinalume_app",
    "GRANT UPDATE (left_at, updated_at) ON public.call_participants TO sinalume_app",
    # Convites: sem SELECT de token_hmac; só anular (revoked_at).
    "GRANT SELECT (id, call_id, expires_at, used_at, used_by, revoked_at, created_at, updated_at, deleted_at)"
    " ON public.call_invites TO sinalume_app",
    "GRANT INSERT (id, call_id, token_hmac, expires_at, used_at, used_by, revoked_at, created_at, updated_at,"
    " deleted_at) ON public.call_invites TO sinalume_app",
    "GRANT UPDATE (revoked_at, updated_at) ON public.call_invites TO sinalume_app",
]

# Aceita um convite para o usuário do contexto. Devolve o id da chamada, ou NULL em qualquer recusa
# (inexistente, usado, anulado, vencido, chamada encerrada ou vencida, quem criou, já participante,
# chamada cheia): a API responde sempre a mesma mensagem. Os FOR UPDATE serializam aceites concorrentes.
ACCEPT_INVITE = """
    CREATE FUNCTION public.rooms_accept_invite(p_token_hmac bytea, p_identity text)
    RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    DECLARE
        v_user uuid := public.app_current_user_id();
        i public.call_invites%ROWTYPE;
        c public.calls%ROWTYPE;
        v_count integer;
    BEGIN
        IF v_user IS NULL THEN
            RAISE EXCEPTION 'sem usuário no contexto';
        END IF;
        IF p_identity IS NULL OR pg_catalog.length(p_identity) NOT BETWEEN 8 AND 48 THEN
            RAISE EXCEPTION 'identidade inválida';
        END IF;

        SELECT * INTO i FROM public.call_invites AS x WHERE x.token_hmac = p_token_hmac FOR UPDATE;
        IF NOT FOUND OR i.used_at IS NOT NULL OR i.revoked_at IS NOT NULL OR i.expires_at <= pg_catalog.now() THEN
            RETURN NULL;
        END IF;

        SELECT * INTO c FROM public.calls AS x WHERE x.id = i.call_id FOR UPDATE;
        IF NOT FOUND OR c.ended_at IS NOT NULL OR c.expires_at <= pg_catalog.now() OR c.host_user_id = v_user THEN
            RETURN NULL;
        END IF;

        IF EXISTS (SELECT 1 FROM public.call_participants AS p WHERE p.call_id = c.id AND p.user_id = v_user) THEN
            RETURN NULL;
        END IF;
        SELECT pg_catalog.count(*) INTO v_count FROM public.call_participants AS p WHERE p.call_id = c.id;
        IF v_count >= 2 THEN
            RETURN NULL;
        END IF;

        UPDATE public.call_invites AS x
           SET used_at = pg_catalog.now(), used_by = v_user, updated_at = pg_catalog.now()
         WHERE x.id = i.id;
        INSERT INTO public.call_participants
            (id, call_id, user_id, role, livekit_identity, created_at, updated_at)
        VALUES
            (pg_catalog.gen_random_uuid(), c.id, v_user, 'guest', p_identity, pg_catalog.now(), pg_catalog.now());
        RETURN c.id;
    END
    $$
"""
ACCEPT_SIGNATURE = "public.rooms_accept_invite(bytea, text)"

# Presença vinda do webhook do LiveKit (assinatura já conferida na API). Só mexe em joined_at e
# left_at; repetir o evento não muda o resultado. Devolve quantas linhas mudaram.
WEBHOOK_EVENT = """
    CREATE FUNCTION public.rooms_webhook_event(p_room text, p_identity text, p_event text)
    RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    DECLARE
        v_count integer := 0;
    BEGIN
        IF p_event = 'participant_joined' THEN
            UPDATE public.call_participants AS p
               SET joined_at = pg_catalog.now(), left_at = NULL, updated_at = pg_catalog.now()
              FROM public.calls AS c
             WHERE c.id = p.call_id AND c.livekit_room = p_room AND p.livekit_identity = p_identity;
            GET DIAGNOSTICS v_count = ROW_COUNT;
        ELSIF p_event = 'participant_left' THEN
            UPDATE public.call_participants AS p
               SET left_at = pg_catalog.now(), updated_at = pg_catalog.now()
              FROM public.calls AS c
             WHERE c.id = p.call_id AND c.livekit_room = p_room AND p.livekit_identity = p_identity
               AND p.left_at IS NULL;
            GET DIAGNOSTICS v_count = ROW_COUNT;
        ELSIF p_event = 'room_finished' THEN
            UPDATE public.call_participants AS p
               SET left_at = pg_catalog.now(), updated_at = pg_catalog.now()
              FROM public.calls AS c
             WHERE c.id = p.call_id AND c.livekit_room = p_room AND p.joined_at IS NOT NULL AND p.left_at IS NULL;
            GET DIAGNOSTICS v_count = ROW_COUNT;
        END IF;
        RETURN v_count;
    END
    $$
"""
WEBHOOK_SIGNATURE = "public.rooms_webhook_event(text, text, text)"


def _function_grants(signature: str) -> list[str]:
    return [
        f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION {signature} TO sinalume_app",
    ]


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "calls",
        sa.Column("host_user_id", sa.UUID(), nullable=False),
        sa.Column("livekit_room", sa.String(length=48), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("ended_at", TS, nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["host_user_id"], ["users.id"], name=op.f("fk_calls_host_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calls")),
        sa.UniqueConstraint("livekit_room", name=op.f("uq_calls_livekit_room")),
    )
    op.create_index("ix_calls_host_user_id", "calls", ["host_user_id"], unique=False)
    op.create_table(
        "call_participants",
        sa.Column("call_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "role",
            sa.Enum("host", "guest", name="call_role", native_enum=False, create_constraint=True, length=5),
            nullable=False,
        ),
        sa.Column("livekit_identity", sa.String(length=48), nullable=False),
        sa.Column("joined_at", TS, nullable=True),
        sa.Column("left_at", TS, nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(
            ["call_id"], ["calls.id"], name=op.f("fk_call_participants_call_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_call_participants_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_call_participants")),
        sa.UniqueConstraint("call_id", "user_id", name=op.f("uq_call_participants_call_id_user_id")),
        sa.UniqueConstraint("livekit_identity", name=op.f("uq_call_participants_livekit_identity")),
    )
    op.create_index("ix_call_participants_user_id", "call_participants", ["user_id"], unique=False)
    op.create_table(
        "call_invites",
        sa.Column("call_id", sa.UUID(), nullable=False),
        sa.Column("token_hmac", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("used_at", TS, nullable=True),
        sa.Column("used_by", sa.UUID(), nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        *_base_columns(),
        sa.CheckConstraint("octet_length(token_hmac) = 32", name=op.f("ck_call_invites_token_hmac_len")),
        sa.ForeignKeyConstraint(
            ["call_id"], ["calls.id"], name=op.f("fk_call_invites_call_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["used_by"], ["users.id"], name=op.f("fk_call_invites_used_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_call_invites")),
        sa.UniqueConstraint("token_hmac", name=op.f("uq_call_invites_token_hmac")),
    )
    op.create_index("ix_call_invites_call_id", "call_invites", ["call_id"], unique=False)

    for statement in (
        [IS_PARTICIPANT]
        + _function_grants(IS_PARTICIPANT_SIGNATURE)
        + RLS
        + GRANTS
        + [ACCEPT_INVITE, WEBHOOK_EVENT]
        + _function_grants(ACCEPT_SIGNATURE)
        + _function_grants(WEBHOOK_SIGNATURE)
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {WEBHOOK_SIGNATURE}")
    op.execute(f"DROP FUNCTION IF EXISTS {ACCEPT_SIGNATURE}")
    op.drop_index("ix_call_invites_call_id", table_name="call_invites")
    op.drop_table("call_invites")
    op.drop_index("ix_call_participants_user_id", table_name="call_participants")
    op.drop_table("call_participants")
    op.drop_index("ix_calls_host_user_id", table_name="calls")
    op.drop_table("calls")
    op.execute(f"DROP FUNCTION IF EXISTS {IS_PARTICIPANT_SIGNATURE}")
