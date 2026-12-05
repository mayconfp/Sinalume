"""Regras do auth/ (ver docs/architecture.md).

Acesso ao banco:
- fluxos sem usuário no contexto (cadastro, login, refresh, reset, verificação) usam só as funções
  SECURITY DEFINER da migração, por `text()` com parâmetros nomeados;
- o resto passa por `db.user_session(user_id)` (RLS com app.user_id na transação);
- o ORM nunca seleciona email_hmac nem token_hmac (deferred + raiseload no model; sem grant no banco);
- INSERTs explícitos (`insert(Model).values(...)`), nunca `session.add`: o flush do ORM enviaria
  todas as colunas (inclusive role, email_verified_at, deleted_at, used_at, revoked_at, que a API não
  pode inserir) e um RETURNING dos server defaults. Assim vão só as colunas do grant, sem RETURNING.

E-mails: o service só monta as mensagens (`pending_emails`); o router as envia em background depois
do commit. Assim o tempo de resposta não depende do SMTP (anti-enumeração no cadastro e no reset).
"""

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone

from limits import parse
from sqlalchemy import delete, func, insert, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import Settings
from src.core.kv import KeyValueStore
from src.core.rate_limit import RateLimiter
from src.db.session import DatabaseSessionManager, set_user_context
from src.errors.router import (
    conflict_error,
    forbidden_error,
    not_found_error,
    service_unavailable_error,
    too_many_requests_error,
    unauthorized_error,
    validation_error,
)
from src.module.auth.model import (
    AuditEvent,
    AuthMfa,
    AuthSession,
    MfaRecoveryCode,
    OneTimeToken,
    RevokeReason,
    TokenPurpose,
    User,
    UserStatus,
)
from src.module.auth.schemas import (
    AccountExportOut,
    ChangePasswordIn,
    DeleteAccountIn,
    ExportAccountIn,
    ExportAccountOut,
    ExportCallOut,
    ExportEventOut,
    LoginIn,
    MfaDisableIn,
    MfaEnableIn,
    MfaLoginIn,
    MfaRecoveryCodesIn,
    MfaSetupIn,
    MfaSetupOut,
    MfaStatusOut,
    RegisterIn,
    ResetPasswordIn,
    SessionOut,
    UserOut,
)
from src.module.auth.security import (
    MFA_TICKET_TTL_SECONDS,
    LoginThrottle,
    csrf_bound_to_session,
    deny_sessions,
    mfa_throttle,
    new_csrf_token,
    safe_next,
)
from src.module.rooms.model import Call, CallParticipant
from src.util.crypto import Crypto, new_token
from src.util.email import OutgoingEmail
from src.util.jwt_utils import encode_access_token
from src.util.passwords import hash_password_async, password_policy_problem, verify_password_async
from src.util.qr import qr_matrix
from src.util.timing import min_duration
from src.util.totp import matching_step, new_recovery_codes, new_secret, normalize_recovery_code, provisioning_uri


EXPORT_MAX_ROWS = 1_000
"""Chamadas e eventos de auditoria na exportação: os mais recentes, até este limite."""
logger = logging.getLogger("src.auth")

INVALID_LOGIN = "E-mail ou senha inválidos"
REGISTER_ACCEPTED = "Enviamos um e-mail para concluir o cadastro"
FORGOT_ACCEPTED = "Se o e-mail estiver cadastrado, enviaremos as instruções"
INVALID_LINK = "Link inválido ou expirado"
WRONG_PASSWORD = "Senha atual incorreta"
MFA_REQUIRED = "Informe o código do aplicativo autenticador"
MFA_TICKET_INVALID = "O login expirou. Entre de novo com e-mail e senha"
INVALID_MFA_CODE = "Código inválido"
MFA_ALREADY_ON = "A verificação em duas etapas já está ativa"
MFA_NOT_STARTED = "Comece a ativação de novo"
MFA_NOT_ON = "A verificação em duas etapas não está ativa"
MFA_CODE_REQUIRED = "Informe o código do aplicativo ou um código de recuperação"
BRASILIA = timezone(timedelta(hours=-3), "Brasília")
"""Horário de Brasília (sem horário de verão desde 2019), só para o texto dos e-mails."""
MFA_TICKET_MAX_ATTEMPTS = 5

VERIFY_TOKEN_TTL = timedelta(hours=24)
RESET_TOKEN_TTL = timedelta(minutes=15)

LOOKUP_BY_EMAIL = text("SELECT user_id, password_hash, status FROM public.auth_lookup_by_email(:email_hmac)")
ROTATE_REFRESH = text(
    "SELECT outcome, user_id, session_id, family_id, role, mfa"
    " FROM public.auth_rotate_refresh(:token_hmac, :new_token_hmac, :new_expires_at)"
)
CONSUME_TOKEN = text("SELECT public.auth_consume_token(:token_hmac, :purpose)")
CONSUME_RECOVERY_CODE = text("SELECT public.auth_consume_recovery_code(:code_hmac)")
RECORD_EVENT = text("SELECT public.auth_record_event(:user_id, :action, :request_id, :ip_hmac)")


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class AuthContext:
    user_id: uuid.UUID
    session_id: uuid.UUID  # família do refresh (sid do JWT)
    role: str
    mfa: bool = False  # a sessão passou pelo segundo fator


@dataclass(frozen=True)
class IssuedSession:
    access_token: str
    refresh_token: str
    csrf_token: str
    next: str = "/"


@dataclass(frozen=True)
class MfaChallenge:
    """Senha certa e MFA ativo: em vez da sessão, um tíquete para o segundo passo."""

    ticket: str
    next: str


@dataclass(frozen=True)
class MfaEnabled:
    issued: IssuedSession
    recovery_codes: list[str]


@dataclass
class RequestInfo:
    ip: str
    request_id: str | None


@dataclass
class AuthService:
    settings: Settings
    db: DatabaseSessionManager
    kv: KeyValueStore
    crypto: Crypto
    limiter: RateLimiter
    info: RequestInfo
    pending_emails: list[OutgoingEmail] = field(default_factory=list)

    # --- auxiliares -------------------------------------------------------------------------------

    @property
    def access_ttl(self) -> timedelta:
        return timedelta(minutes=self.settings.ACCESS_TOKEN_TTL_MINUTES)

    @property
    def refresh_ttl(self) -> timedelta:
        return timedelta(days=self.settings.REFRESH_TOKEN_TTL_DAYS)

    @property
    def deny_ttl(self) -> int:
        return int(self.access_ttl.total_seconds()) + 60

    async def _route_limit(self, limit: str, keys: list[str]) -> None:
        try:
            wait = await self.limiter.check(keys, parse(limit))
        except Exception as exc:  # noqa: BLE001 - storage fora do ar: fail-closed
            logger.error("Rate limit do auth indisponível: %s", type(exc).__name__)
            raise service_unavailable_error() from None
        if wait is not None:
            raise too_many_requests_error(retry_after=wait)

    def _ip_hmac(self) -> bytes:
        return self.crypto.ip_hmac(self.info.ip)

    async def _audit(self, session: AsyncSession, user_id: uuid.UUID, action: str) -> None:
        await session.execute(
            insert(AuditEvent).values(
                user_id=user_id, action=action, request_id=self.info.request_id, ip_hmac=self._ip_hmac()
            )
        )

    async def _audit_without_context(self, session: AsyncSession, user_id: uuid.UUID | None, action: str) -> None:
        await session.execute(
            RECORD_EVENT,
            {"user_id": user_id, "action": action, "request_id": self.info.request_id, "ip_hmac": self._ip_hmac()},
        )

    def _link(self, path: str, token: str) -> str:
        # Token no fragmento: não vai para logs de servidor nem para o Referer.
        return f"{self.settings.APP_PUBLIC_URL}{path}#token={token}"

    def _issue(
        self, user_id: uuid.UUID, family_id: uuid.UUID, role: str, refresh_token: str, mfa: bool = False
    ) -> IssuedSession:
        access = encode_access_token(
            secret=self.settings.JWT_SECRET_KEY.get_secret_value(),
            issuer=self.settings.JWT_ISSUER,
            audience=self.settings.JWT_AUDIENCE,
            ttl=self.access_ttl,
            user_id=user_id,
            session_id=family_id,
            role=role,
            mfa=mfa,
        )
        csrf = new_csrf_token(self.settings.CSRF_SECRET_KEY.get_secret_value(), family_id)
        return IssuedSession(access_token=access, refresh_token=refresh_token, csrf_token=csrf)

    async def _insert_session(
        self, session: AsyncSession, user_id: uuid.UUID, family_id: uuid.UUID, refresh_token: str, mfa: bool = False
    ) -> None:
        now = utcnow()
        await session.execute(
            insert(AuthSession).values(
                user_id=user_id,
                family_id=family_id,
                token_hmac=self.crypto.token_hmac(refresh_token),
                expires_at=now + self.refresh_ttl,
                last_used_at=now,
                mfa_at=now if mfa else None,
            )
        )

    @staticmethod
    async def _revoke_all(session: AsyncSession, user_id: uuid.UUID, reason: RevokeReason) -> list[uuid.UUID]:
        families = list(
            (
                await session.execute(
                    select(AuthSession.family_id)
                    .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
                    .distinct()
                )
            ).scalars()
        )
        now = utcnow()
        await session.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return families

    @staticmethod
    async def _revoke_family(session: AsyncSession, family_id: uuid.UUID, reason: RevokeReason) -> None:
        now = utcnow()
        await session.execute(
            update(AuthSession)
            .where(AuthSession.family_id == family_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason, updated_at=now)
            .execution_options(synchronize_session=False)
        )

    async def _check_current_password(self, user: User, password: str) -> None:
        """Re-autenticação (troca de senha, exclusão): com o mesmo bloqueio progressivo do login."""
        throttle = LoginThrottle(self.kv)
        key = f"user-{user.id.hex}"
        wait = await throttle.retry_after(key, self.info.ip)
        if wait:
            raise too_many_requests_error(retry_after=wait)
        valid, _ = await verify_password_async(password, user.password_hash)
        if not valid:
            await throttle.failure(key, self.info.ip)
            raise validation_error(WRONG_PASSWORD)
        await throttle.success(key)

    async def _step_up(self, user: User, password: str, code: str | None, recovery_code: str | None) -> None:
        """Reautenticação completa de ação sensível (docs/architecture.md): a senha e, com o MFA
        ativo, também o código do app ou um código de recuperação, com os dois bloqueios progressivos."""
        await self._check_current_password(user, password)
        async with self.db.user_session(user.id) as session:
            mfa = await self._get_mfa(session, user.id)
        if mfa is None or mfa.enabled_at is None:
            return
        await self._mfa_route_limit(user.id)
        await self._mfa_locked(user.id)
        if code is None and recovery_code is None:
            raise validation_error(MFA_CODE_REQUIRED)
        async with self.db.user_session(user.id) as session:
            ok = await self._second_factor(session, user.id, code, recovery_code)
        if not ok:
            await self._mfa_failed(user.id)
            raise validation_error(INVALID_MFA_CODE)
        await self._mfa_succeeded(user.id)

    # --- cadastro e verificação -------------------------------------------------------------------

    @property
    def min_response_seconds(self) -> float:
        return self.settings.AUTH_MIN_RESPONSE_MS / 1000

    async def register(self, data: RegisterIn) -> str:
        """Mesma resposta e mesmo tempo exista ou não o e-mail.

        A existência é detectada sem SELECT em email_hmac: pela função auth_lookup_by_email (DEFINER)
        e, na corrida ou com conta excluída, pela UNIQUE de email_hmac (IntegrityError num SAVEPOINT).
        O rate limit e a política de senha não dependem do e-mail existir e respondem na hora; o
        resto leva sempre o tempo mínimo (AUTH_MIN_RESPONSE_MS).
        """
        await self._route_limit(self.settings.AUTH_REGISTER_RATE_LIMIT, [f"auth-register:ip:{self.info.ip}"])
        problem = password_policy_problem(data.password, data.email)
        if problem:
            raise validation_error(problem)
        async with min_duration(self.min_response_seconds, "auth.register"):
            return await self._register_account(data)

    async def _register_account(self, data: RegisterIn) -> str:
        password_hash = await hash_password_async(data.password)
        email_hmac = self.crypto.email_hmac(data.email)
        now = utcnow()
        async with self.db.session() as session:
            existing = (await session.execute(LOOKUP_BY_EMAIL, {"email_hmac": email_hmac})).first()
            if existing is not None:
                await self._audit_without_context(session, existing.user_id, "register_existing_email")
                self.pending_emails.append(
                    OutgoingEmail(
                        to=data.email,
                        kind="register_existing",
                        subject="Tentativa de cadastro no Sinalume",
                        body=(
                            "Alguém tentou criar uma conta no Sinalume com este e-mail.\n"
                            "Se foi você, entre na sua conta ou recupere a senha em "
                            f"{self.settings.APP_PUBLIC_URL}/entrar.\n"
                            "Se não foi você, ignore esta mensagem."
                        ),
                    )
                )
                return REGISTER_ACCEPTED

            user_id = uuid.uuid4()
            await set_user_context(session, user_id)
            try:
                async with session.begin_nested():
                    # Sem `role`: vale o default 'USER' do banco (a API não tem grant nessa coluna).
                    await session.execute(
                        insert(User).values(
                            id=user_id,
                            email_hmac=email_hmac,
                            email_encrypted=self.crypto.encrypt(data.email),
                            password_hash=password_hash,
                            status=UserStatus.PENDING_VERIFICATION,
                            terms_version=self.settings.TERMS_VERSION,
                            terms_accepted_at=now,
                            adult_declared_at=now,
                        )
                    )
            except IntegrityError:
                # Corrida entre dois cadastros, ou e-mail de conta excluída (fora do lookup):
                # mesma resposta, sem e-mail (a conta excluída não é contatada).
                await self._audit_without_context(session, None, "register_existing_email")
                return REGISTER_ACCEPTED

            token = new_token()
            await session.execute(
                insert(OneTimeToken).values(
                    user_id=user_id,
                    purpose=TokenPurpose.VERIFY_EMAIL,
                    token_hmac=self.crypto.token_hmac(token),
                    expires_at=now + VERIFY_TOKEN_TTL,
                )
            )
            await self._audit(session, user_id, "registered")

        self.pending_emails.append(
            OutgoingEmail(
                to=data.email,
                kind="verify_email",
                subject="Confirme seu e-mail no Sinalume",
                body=(
                    "Para concluir o cadastro, abra o link abaixo (vale 24 horas):\n"
                    f"{self._link('/verificar-email', token)}\n"
                    "Se você não pediu este cadastro, ignore esta mensagem."
                ),
            )
        )
        return REGISTER_ACCEPTED

    async def verify_email(self, token: str) -> None:
        async with self.db.session() as session:
            user_id = (
                await session.execute(
                    CONSUME_TOKEN,
                    {"token_hmac": self.crypto.token_hmac(token), "purpose": TokenPurpose.VERIFY_EMAIL.value},
                )
            ).scalar_one()
            if user_id is None:
                raise validation_error(INVALID_LINK)
            await set_user_context(session, user_id)
            user = await session.get(User, user_id)
            if user is None:
                raise validation_error(INVALID_LINK)
            now = utcnow()
            if user.status == UserStatus.PENDING_VERIFICATION:
                user.status = UserStatus.ACTIVE
            if user.email_verified_at is None:
                user.email_verified_at = now
            await self._audit(session, user_id, "email_verified")

    # --- login, refresh e logout ------------------------------------------------------------------

    async def login(self, data: LoginIn) -> IssuedSession | MfaChallenge:
        await self._route_limit(self.settings.AUTH_LOGIN_RATE_LIMIT, [f"auth-login:ip:{self.info.ip}"])
        email_hmac = self.crypto.email_hmac(data.email)
        email_key = self.crypto.key_id(email_hmac)
        throttle = LoginThrottle(self.kv)
        wait = await throttle.retry_after(email_key, self.info.ip)
        if wait:
            raise too_many_requests_error(retry_after=wait)

        async with self.db.session() as session:
            found = (await session.execute(LOOKUP_BY_EMAIL, {"email_hmac": email_hmac})).first()
        # Sempre uma verificação Argon2 (hash fictício se o e-mail não existe): mesmo tempo e corpo.
        valid, new_hash = await verify_password_async(data.password, found.password_hash if found else None)
        if not valid or found is None or found.status != UserStatus.ACTIVE.value:
            await throttle.failure(email_key, self.info.ip)
            async with self.db.session() as session:
                await self._audit_without_context(session, found.user_id if found else None, "login_failed")
            raise unauthorized_error(INVALID_LOGIN)

        await throttle.success(email_key)
        user_id = found.user_id
        family_id = uuid.uuid4()
        refresh_token = new_token()
        async with self.db.user_session(user_id) as session:
            user = await session.get(User, user_id)
            if user is None or user.deleted_at is not None:
                raise unauthorized_error(INVALID_LOGIN)
            if new_hash:
                user.password_hash = new_hash  # rehash: parâmetros do Argon2 mudaram
            mfa = await self._get_mfa(session, user_id)
            mfa_on = mfa is not None and mfa.enabled_at is not None
            if mfa_on:
                await self._audit(session, user_id, "login_mfa_required")
            else:
                await self._insert_session(session, user_id, family_id, refresh_token)
                await self._audit(session, user_id, "login")
            role = user.role.value
        if mfa_on:
            return await self._new_mfa_ticket(user_id, safe_next(data.next))
        issued = self._issue(user_id, family_id, role, refresh_token)
        return IssuedSession(
            access_token=issued.access_token,
            refresh_token=issued.refresh_token,
            csrf_token=issued.csrf_token,
            next=safe_next(data.next),
        )

    async def refresh(self, refresh_token: str | None, csrf_token: str) -> IssuedSession:
        await self._route_limit(self.settings.AUTH_REFRESH_RATE_LIMIT, [f"auth-refresh:ip:{self.info.ip}"])
        if not refresh_token or len(refresh_token) > 128:
            raise unauthorized_error()
        csrf_secret = self.settings.CSRF_SECRET_KEY.get_secret_value()
        new_refresh = new_token()
        async with self.db.session() as session:
            row = (
                await session.execute(
                    ROTATE_REFRESH,
                    {
                        "token_hmac": self.crypto.token_hmac(refresh_token),
                        "new_token_hmac": self.crypto.token_hmac(new_refresh),
                        "new_expires_at": utcnow() + self.refresh_ttl,
                    },
                )
            ).one()
            if row.outcome == "invalid":
                await self._audit_without_context(session, None, "refresh_invalid")
                outcome = "invalid"
            else:
                # CSRF ligado à família. Falhou: a exceção desfaz a transação (nem rotação nem revogação).
                if not csrf_bound_to_session(csrf_secret, csrf_token, row.family_id):
                    raise forbidden_error()
                if row.outcome == "reuse":
                    await self._audit_without_context(session, row.user_id, "refresh_reuse_detected")
                outcome = row.outcome

        if outcome == "reuse":
            await deny_sessions(self.kv, [row.family_id], self.deny_ttl)
            logger.warning("Reuso de refresh token detectado: família revogada")
        if outcome != "ok":
            raise unauthorized_error()
        return self._issue(row.user_id, row.family_id, row.role, new_refresh, mfa=bool(row.mfa))

    async def logout(self, ctx: AuthContext) -> None:
        async with self.db.user_session(ctx.user_id) as session:
            await self._revoke_family(session, ctx.session_id, RevokeReason.LOGOUT)
            await self._audit(session, ctx.user_id, "logout")
        await deny_sessions(self.kv, [ctx.session_id], self.deny_ttl)

    async def logout_all(self, ctx: AuthContext) -> None:
        async with self.db.user_session(ctx.user_id) as session:
            families = await self._revoke_all(session, ctx.user_id, RevokeReason.LOGOUT)
            await self._audit(session, ctx.user_id, "logout_all")
        await deny_sessions(self.kv, list({*families, ctx.session_id}), self.deny_ttl)

    # --- sessões ----------------------------------------------------------------------------------

    async def list_sessions(self, ctx: AuthContext) -> list[SessionOut]:
        async with self.db.user_session(ctx.user_id) as session:
            rows = (
                await session.execute(
                    select(AuthSession)
                    .where(
                        AuthSession.revoked_at.is_(None),
                        AuthSession.used_at.is_(None),
                        AuthSession.expires_at > utcnow(),
                    )
                    .order_by(AuthSession.created_at.desc())
                    .limit(100)
                )
            ).scalars()
            return [
                SessionOut(
                    id=row.id,
                    created_at=row.created_at,
                    last_used_at=row.last_used_at,
                    device_label=row.device_label,
                    current=row.family_id == ctx.session_id,
                )
                for row in rows
            ]

    async def revoke_session(self, ctx: AuthContext, session_id: uuid.UUID) -> None:
        """Sessão de outro usuário: o RLS a esconde e a resposta é 404 (sem confirmar que existe)."""
        async with self.db.user_session(ctx.user_id) as session:
            row = (
                await session.execute(
                    select(AuthSession).where(
                        AuthSession.id == session_id,
                        AuthSession.user_id == ctx.user_id,
                        AuthSession.revoked_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise not_found_error()
            await self._revoke_family(session, row.family_id, RevokeReason.LOGOUT)
            await self._audit(session, ctx.user_id, "session_revoked")
            family_id = row.family_id
        await deny_sessions(self.kv, [family_id], self.deny_ttl)

    # --- conta ------------------------------------------------------------------------------------

    async def me(self, user: User) -> UserOut:
        async with self.db.user_session(user.id) as session:
            mfa = await self._get_mfa(session, user.id)
        return UserOut(
            id=user.id,
            role=user.role,
            email=self.crypto.decrypt(user.email_encrypted),
            email_verified=user.email_verified_at is not None,
            mfa_enabled=mfa is not None and mfa.enabled_at is not None,
            created_at=user.created_at,
        )

    async def export_account(self, ctx: AuthContext, user: User, data: ExportAccountIn) -> AccountExportOut:
        """Os dados da pessoa (LGPD, art. 18), lidos com o RLS dela, depois da reautenticação completa.
        O pedido fica no log de auditoria e a pessoa recebe um aviso por e-mail."""
        await self._route_limit(
            self.settings.AUTH_EXPORT_RATE_LIMIT,
            [f"auth-export:user:{user.id.hex}", f"auth-export:ip:{self.info.ip}"],
        )
        await self._step_up(user, data.password, data.code, data.recovery_code)
        sessions = await self.list_sessions(ctx)
        async with self.db.user_session(user.id) as session:
            mfa = await self._get_mfa(session, user.id)
            calls = (
                await session.execute(
                    select(CallParticipant.call_id, CallParticipant.role, Call.created_at, CallParticipant.joined_at,
                           CallParticipant.left_at, Call.ended_at)
                    .join(Call, Call.id == CallParticipant.call_id)
                    .where(CallParticipant.user_id == user.id)
                    .order_by(Call.created_at.desc())
                    .limit(EXPORT_MAX_ROWS)
                )
            ).all()
            events = (
                await session.execute(
                    select(AuditEvent.action, AuditEvent.created_at)
                    .where(AuditEvent.user_id == user.id)
                    .order_by(AuditEvent.created_at.desc())
                    .limit(EXPORT_MAX_ROWS)
                )
            ).all()
            await self._audit(session, user.id, "data_exported")
        exported_at = utcnow()
        email = self.crypto.decrypt(user.email_encrypted)
        self.pending_emails.append(data_exported_email(email, exported_at, self.settings.APP_PUBLIC_URL))
        return AccountExportOut(
            exported_at=exported_at,
            account=ExportAccountOut(
                email=email,
                role=user.role,
                created_at=user.created_at,
                email_verified_at=user.email_verified_at,
                terms_version=user.terms_version,
                terms_accepted_at=user.terms_accepted_at,
                adult_declared_at=user.adult_declared_at,
                mfa_enabled_at=mfa.enabled_at if mfa is not None else None,
            ),
            sessions=sessions,
            calls=[
                ExportCallOut(call_id=c.call_id, role=c.role.value, created_at=c.created_at, joined_at=c.joined_at,
                              left_at=c.left_at, ended_at=c.ended_at)
                for c in calls
            ],
            events=[ExportEventOut(action=e.action, created_at=e.created_at) for e in events],
        )

    async def change_password(self, ctx: AuthContext, user: User, data: ChangePasswordIn) -> IssuedSession:
        await self._step_up(user, data.current_password, data.code, data.recovery_code)
        email = self.crypto.decrypt(user.email_encrypted)
        problem = password_policy_problem(data.new_password, email)
        if problem:
            raise validation_error(problem)
        new_hash = await hash_password_async(data.new_password)
        family_id = uuid.uuid4()
        refresh_token = new_token()
        async with self.db.user_session(ctx.user_id) as session:
            current = await session.get(User, ctx.user_id)
            if current is None:
                raise unauthorized_error()
            current.password_hash = new_hash
            families = await self._revoke_all(session, ctx.user_id, RevokeReason.PASSWORD_CHANGED)
            # Todas as sessões caem; este aparelho recebe uma sessão nova.
            await self._insert_session(session, ctx.user_id, family_id, refresh_token)
            await self._audit(session, ctx.user_id, "password_changed")
            role = current.role.value
        await deny_sessions(self.kv, list({*families, ctx.session_id}), self.deny_ttl)
        self.pending_emails.append(self._password_changed_email(email))
        return self._issue(ctx.user_id, family_id, role, refresh_token)

    async def delete_account(self, ctx: AuthContext, user: User, data: DeleteAccountIn) -> None:
        await self._step_up(user, data.password, data.code, data.recovery_code)
        async with self.db.user_session(ctx.user_id) as session:
            current = await session.get(User, ctx.user_id)
            if current is None:
                raise unauthorized_error()
            now = utcnow()
            current.deleted_at = now
            current.status = UserStatus.DISABLED
            families = await self._revoke_all(session, ctx.user_id, RevokeReason.ACCOUNT_DELETED)
            await self._audit(session, ctx.user_id, "account_deleted")
        await deny_sessions(self.kv, list({*families, ctx.session_id}), self.deny_ttl)

    # --- esqueci a senha --------------------------------------------------------------------------

    async def forgot_password(self, email: str) -> str:
        email_hmac = self.crypto.email_hmac(email)
        await self._route_limit(
            self.settings.AUTH_FORGOT_RATE_LIMIT,
            [f"auth-forgot:ip:{self.info.ip}", f"auth-forgot:email:{self.crypto.key_id(email_hmac)}"],
        )
        # Sem o tempo mínimo, o e-mail inexistente responderia logo depois da consulta.
        async with min_duration(self.min_response_seconds, "auth.forgot_password"):
            return await self._request_reset(email, email_hmac)

    async def _request_reset(self, email: str, email_hmac: bytes) -> str:
        async with self.db.session() as session:
            found = (await session.execute(LOOKUP_BY_EMAIL, {"email_hmac": email_hmac})).first()
            if found is None or found.status == UserStatus.DISABLED.value:
                return FORGOT_ACCEPTED
            await set_user_context(session, found.user_id)
            now = utcnow()
            # Um token novo invalida os anteriores do mesmo propósito.
            await session.execute(
                update(OneTimeToken)
                .where(
                    OneTimeToken.user_id == found.user_id,
                    OneTimeToken.purpose == TokenPurpose.RESET_PASSWORD,
                    OneTimeToken.used_at.is_(None),
                )
                .values(used_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            token = new_token()
            await session.execute(
                insert(OneTimeToken).values(
                    user_id=found.user_id,
                    purpose=TokenPurpose.RESET_PASSWORD,
                    token_hmac=self.crypto.token_hmac(token),
                    expires_at=now + RESET_TOKEN_TTL,
                )
            )
            await self._audit(session, found.user_id, "password_reset_requested")
        self.pending_emails.append(
            OutgoingEmail(
                to=email,
                kind="reset_password",
                subject="Redefinição de senha do Sinalume",
                body=(
                    "Para criar uma senha nova, abra o link abaixo (vale 15 minutos e só uma vez):\n"
                    f"{self._link('/redefinir-senha', token)}\n"
                    "Se você não pediu, ignore esta mensagem: sua senha continua a mesma."
                ),
            )
        )
        return FORGOT_ACCEPTED

    async def reset_password(self, data: ResetPasswordIn) -> None:
        async with self.db.session() as session:
            user_id = (
                await session.execute(
                    CONSUME_TOKEN,
                    {"token_hmac": self.crypto.token_hmac(data.token), "purpose": TokenPurpose.RESET_PASSWORD.value},
                )
            ).scalar_one()
            if user_id is None:
                raise validation_error(INVALID_LINK)
            await set_user_context(session, user_id)
            user = await session.get(User, user_id)
            if user is None:
                raise validation_error(INVALID_LINK)
            email = self.crypto.decrypt(user.email_encrypted)
            problem = password_policy_problem(data.new_password, email)
            if problem:
                raise validation_error(problem)  # desfaz a transação: o token continua válido
            user.password_hash = await hash_password_async(data.new_password)
            if user.status == UserStatus.PENDING_VERIFICATION:
                # Quem abriu o link do e-mail provou que é dono dele.
                user.status = UserStatus.ACTIVE
                user.email_verified_at = utcnow()
            families = await self._revoke_all(session, user_id, RevokeReason.PASSWORD_CHANGED)
            await self._audit(session, user_id, "password_reset")
        await deny_sessions(self.kv, families, self.deny_ttl)
        self.pending_emails.append(self._password_changed_email(email))

    # --- MFA (TOTP), ver docs/architecture.md ---------------------------------------------------------

    @staticmethod
    async def _get_mfa(session: AsyncSession, user_id: uuid.UUID) -> AuthMfa | None:
        return (await session.execute(select(AuthMfa).where(AuthMfa.user_id == user_id))).scalar_one_or_none()

    async def _mfa_route_limit(self, user_id: uuid.UUID) -> None:
        await self._route_limit(
            self.settings.AUTH_MFA_RATE_LIMIT, [f"auth-mfa:ip:{self.info.ip}", f"auth-mfa:user:{user_id.hex}"]
        )

    async def _mfa_locked(self, user_id: uuid.UUID) -> None:
        wait = await mfa_throttle(self.kv).retry_after(f"user-{user_id.hex}", self.info.ip)
        if wait:
            raise too_many_requests_error(retry_after=wait)

    async def _mfa_failed(self, user_id: uuid.UUID) -> None:
        await mfa_throttle(self.kv).failure(f"user-{user_id.hex}", self.info.ip)
        async with self.db.user_session(user_id) as session:
            await self._audit(session, user_id, "mfa_failed")

    async def _mfa_succeeded(self, user_id: uuid.UUID) -> None:
        await mfa_throttle(self.kv).success(f"user-{user_id.hex}")

    async def _accept_totp(self, session: AsyncSession, mfa: AuthMfa, code: str) -> bool:
        """Confere o código (±1 passo) e grava o passo dele. Anti-replay na janela inteira: só passa
        um passo maior que o último aceito, numa troca atômica (de dois envios simultâneos, só um)."""
        step = matching_step(self.crypto.decrypt(mfa.secret_encrypted), code)
        if step is None:
            return False
        result = await session.execute(
            update(AuthMfa)
            .where(AuthMfa.id == mfa.id, or_(AuthMfa.last_step.is_(None), AuthMfa.last_step < step))
            .values(last_step=step, updated_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def _second_factor(
        self, session: AsyncSession, user_id: uuid.UUID, code: str | None, recovery_code: str | None
    ) -> bool:
        """Código do app ou de recuperação (uso único). Só vale com o MFA ativo."""
        mfa = await self._get_mfa(session, user_id)
        if mfa is None or mfa.enabled_at is None:
            return False
        if code is not None:
            return await self._accept_totp(session, mfa, code)
        if recovery_code is None:
            return False
        code_hmac = self.crypto.recovery_code_hmac(user_id, normalize_recovery_code(recovery_code))
        used = bool((await session.execute(CONSUME_RECOVERY_CODE, {"code_hmac": code_hmac})).scalar_one())
        if used:
            await self._audit(session, user_id, "mfa_recovery_used")
        return used

    async def _replace_recovery_codes(self, session: AsyncSession, user_id: uuid.UUID) -> list[str]:
        codes = new_recovery_codes()
        await session.execute(
            delete(MfaRecoveryCode)
            .where(MfaRecoveryCode.user_id == user_id)
            .execution_options(synchronize_session=False)
        )
        for code in codes:
            await session.execute(
                insert(MfaRecoveryCode).values(
                    user_id=user_id,
                    code_hmac=self.crypto.recovery_code_hmac(user_id, normalize_recovery_code(code)),
                )
            )
        return codes

    def _ticket_key(self, ticket: str) -> str:
        return f"mfa:ticket:{self.crypto.key_id(self.crypto.mfa_ticket_hmac(ticket))}"

    async def _new_mfa_ticket(self, user_id: uuid.UUID, next_path: str) -> MfaChallenge:
        """Tíquete opaco no cookie; no Redis, só o HMAC dele, com o usuário, o `next` e as falhas."""
        ticket = new_token()
        value = {"u": str(user_id), "n": next_path, "f": 0, "exp": time.time() + MFA_TICKET_TTL_SECONDS}
        await self.kv.set(self._ticket_key(ticket), json.dumps(value), MFA_TICKET_TTL_SECONDS)
        return MfaChallenge(ticket=ticket, next=next_path)

    async def _take_ticket(self, ticket: str | None) -> tuple[str, dict, uuid.UUID]:
        """Retira o tíquete do Redis de forma atômica (GETDEL): um envio simultâneo não o encontra."""
        if not ticket or len(ticket) > 128:
            raise unauthorized_error(MFA_TICKET_INVALID)
        key = self._ticket_key(ticket)
        raw = await self.kv.take(key)
        try:
            stored = json.loads(raw) if raw else None
            user_id = uuid.UUID(str(stored["u"]))
            expired = float(stored["exp"]) <= time.time()
        except (ValueError, KeyError, TypeError):
            raise unauthorized_error(MFA_TICKET_INVALID) from None
        if expired:
            raise unauthorized_error(MFA_TICKET_INVALID)
        return key, stored, user_id

    async def _return_ticket(self, key: str, stored: dict, *, failed: bool) -> None:
        """Devolve o tíquete com o prazo que sobrava. Na quinta falha ele não volta."""
        failures = int(stored.get("f", 0)) + (1 if failed else 0)
        remaining = int(float(stored["exp"]) - time.time())
        if failures >= MFA_TICKET_MAX_ATTEMPTS or remaining <= 0:
            return
        await self.kv.set(key, json.dumps({**stored, "f": failures}), remaining)

    async def login_mfa(self, ticket: str | None, data: MfaLoginIn) -> IssuedSession:
        await self._route_limit(self.settings.AUTH_MFA_RATE_LIMIT, [f"auth-mfa:ip:{self.info.ip}"])
        key, stored, user_id = await self._take_ticket(ticket)
        try:
            await self._route_limit(self.settings.AUTH_MFA_RATE_LIMIT, [f"auth-mfa:user:{user_id.hex}"])
            await self._mfa_locked(user_id)
        except Exception:
            await self._return_ticket(key, stored, failed=False)
            raise
        async with self.db.user_session(user_id) as session:
            ok = await self._second_factor(session, user_id, data.code, data.recovery_code)
        if not ok:
            await self._mfa_failed(user_id)
            await self._return_ticket(key, stored, failed=True)
            raise unauthorized_error(INVALID_MFA_CODE)

        await self._mfa_succeeded(user_id)
        family_id = uuid.uuid4()
        refresh_token = new_token()
        async with self.db.user_session(user_id) as session:
            user = await session.get(User, user_id)
            if user is None or user.deleted_at is not None or user.status != UserStatus.ACTIVE:
                raise unauthorized_error(MFA_TICKET_INVALID)
            await self._insert_session(session, user_id, family_id, refresh_token, mfa=True)
            await self._audit(session, user_id, "login")
            role = user.role.value
        issued = self._issue(user_id, family_id, role, refresh_token, mfa=True)
        return IssuedSession(
            access_token=issued.access_token,
            refresh_token=issued.refresh_token,
            csrf_token=issued.csrf_token,
            next=safe_next(stored.get("n")),
        )

    async def mfa_status(self, ctx: AuthContext) -> MfaStatusOut:
        async with self.db.user_session(ctx.user_id) as session:
            mfa = await self._get_mfa(session, ctx.user_id)
            left = (
                await session.execute(
                    select(func.count(MfaRecoveryCode.id)).where(
                        MfaRecoveryCode.user_id == ctx.user_id, MfaRecoveryCode.used_at.is_(None)
                    )
                )
            ).scalar_one()
        enabled = mfa is not None and mfa.enabled_at is not None
        return MfaStatusOut(
            enabled=enabled, pending=mfa is not None and not enabled, recovery_codes_left=left if enabled else 0
        )

    async def mfa_setup(self, ctx: AuthContext, user: User, data: MfaSetupIn) -> MfaSetupOut:
        """Gera o segredo e o guarda cifrado (MultiFernet), ainda inativo (`enabled_at` nulo).
        Um setup repetido antes da ativação troca o segredo pendente."""
        await self._mfa_route_limit(ctx.user_id)
        await self._check_current_password(user, data.password)
        secret = new_secret()
        encrypted = self.crypto.encrypt(secret)
        async with self.db.user_session(ctx.user_id) as session:
            mfa = await self._get_mfa(session, ctx.user_id)
            if mfa is not None and mfa.enabled_at is not None:
                raise conflict_error(MFA_ALREADY_ON)
            if mfa is None:
                await session.execute(insert(AuthMfa).values(user_id=ctx.user_id, secret_encrypted=encrypted))
            else:
                await session.execute(
                    update(AuthMfa)
                    .where(AuthMfa.id == mfa.id)
                    .values(secret_encrypted=encrypted, last_step=None, updated_at=utcnow())
                    .execution_options(synchronize_session=False)
                )
            await self._audit(session, ctx.user_id, "mfa_setup_started")
        uri = provisioning_uri(secret, self.crypto.decrypt(user.email_encrypted))
        return MfaSetupOut(secret=secret, otpauth_uri=uri, qr=qr_matrix(uri))

    async def mfa_enable(self, ctx: AuthContext, user: User, data: MfaEnableIn) -> MfaEnabled:
        """Ativa só com um código válido do app. Todas as sessões caem; este aparelho recebe uma nova,
        já marcada com o segundo fator."""
        await self._mfa_route_limit(ctx.user_id)
        await self._mfa_locked(ctx.user_id)
        family_id = uuid.uuid4()
        refresh_token = new_token()
        codes: list[str] = []
        families: list[uuid.UUID] = []
        async with self.db.user_session(ctx.user_id) as session:
            mfa = await self._get_mfa(session, ctx.user_id)
            if mfa is None:
                raise validation_error(MFA_NOT_STARTED)
            if mfa.enabled_at is not None:
                raise conflict_error(MFA_ALREADY_ON)
            accepted = await self._accept_totp(session, mfa, data.code)
            if accepted:
                now = utcnow()
                await session.execute(
                    update(AuthMfa)
                    .where(AuthMfa.id == mfa.id)
                    .values(enabled_at=now, updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                codes = await self._replace_recovery_codes(session, ctx.user_id)
                families = await self._revoke_all(session, ctx.user_id, RevokeReason.MFA_CHANGED)
                await self._insert_session(session, ctx.user_id, family_id, refresh_token, mfa=True)
                await self._audit(session, ctx.user_id, "mfa_enabled")
        if not accepted:
            await self._mfa_failed(ctx.user_id)
            raise validation_error(INVALID_MFA_CODE)
        await self._mfa_succeeded(ctx.user_id)
        await deny_sessions(self.kv, list({*families, ctx.session_id}), self.deny_ttl)
        self.pending_emails.append(self._mfa_email(user, "enabled"))
        issued = self._issue(ctx.user_id, family_id, user.role.value, refresh_token, mfa=True)
        return MfaEnabled(issued=issued, recovery_codes=codes)

    async def _mfa_on_and_factor(
        self, session: AsyncSession, user_id: uuid.UUID, code: str | None, recovery_code: str | None
    ) -> bool:
        mfa = await self._get_mfa(session, user_id)
        if mfa is None or mfa.enabled_at is None:
            raise validation_error(MFA_NOT_ON)
        return await self._second_factor(session, user_id, code, recovery_code)

    async def mfa_disable(self, ctx: AuthContext, user: User, data: MfaDisableIn) -> IssuedSession:
        """Exige a senha e um código (do app ou de recuperação) na mesma requisição."""
        await self._mfa_route_limit(ctx.user_id)
        await self._check_current_password(user, data.password)
        await self._mfa_locked(ctx.user_id)
        family_id = uuid.uuid4()
        refresh_token = new_token()
        families: list[uuid.UUID] = []
        async with self.db.user_session(ctx.user_id) as session:
            ok = await self._mfa_on_and_factor(session, ctx.user_id, data.code, data.recovery_code)
            if ok:
                await session.execute(
                    delete(MfaRecoveryCode)
                    .where(MfaRecoveryCode.user_id == ctx.user_id)
                    .execution_options(synchronize_session=False)
                )
                await session.execute(
                    delete(AuthMfa).where(AuthMfa.user_id == ctx.user_id).execution_options(synchronize_session=False)
                )
                families = await self._revoke_all(session, ctx.user_id, RevokeReason.MFA_CHANGED)
                await self._insert_session(session, ctx.user_id, family_id, refresh_token)
                await self._audit(session, ctx.user_id, "mfa_disabled")
        if not ok:
            await self._mfa_failed(ctx.user_id)
            raise validation_error(INVALID_MFA_CODE)
        await self._mfa_succeeded(ctx.user_id)
        await deny_sessions(self.kv, list({*families, ctx.session_id}), self.deny_ttl)
        self.pending_emails.append(self._mfa_email(user, "disabled"))
        return self._issue(ctx.user_id, family_id, user.role.value, refresh_token)

    async def mfa_regenerate_codes(self, ctx: AuthContext, user: User, data: MfaRecoveryCodesIn) -> list[str]:
        """Exige a senha e um código (do app ou de recuperação). Os códigos antigos deixam de valer."""
        await self._mfa_route_limit(ctx.user_id)
        await self._check_current_password(user, data.password)
        await self._mfa_locked(ctx.user_id)
        codes: list[str] = []
        async with self.db.user_session(ctx.user_id) as session:
            ok = await self._mfa_on_and_factor(session, ctx.user_id, data.code, data.recovery_code)
            if ok:
                codes = await self._replace_recovery_codes(session, ctx.user_id)
                await self._audit(session, ctx.user_id, "mfa_recovery_regenerated")
        if not ok:
            await self._mfa_failed(ctx.user_id)
            raise validation_error(INVALID_MFA_CODE)
        await self._mfa_succeeded(ctx.user_id)
        return codes

    def _mfa_email(self, user: User, change: str) -> OutgoingEmail:
        return mfa_changed_email(self.crypto.decrypt(user.email_encrypted), change, self.settings.APP_PUBLIC_URL)

    def _password_changed_email(self, email: str) -> OutgoingEmail:
        return OutgoingEmail(
            to=email,
            kind="password_changed",
            subject="Sua senha do Sinalume foi alterada",
            body=(
                "A senha da sua conta foi alterada e todas as sessões foram encerradas.\n"
                f"Se não foi você, redefina a senha agora em {self.settings.APP_PUBLIC_URL}/esqueci-a-senha."
            ),
        )


async def purge_deleted_accounts(owner_session: AsyncSession, grace_days: int) -> int:
    """Remoção definitiva das contas excluídas há mais de `grace_days` (LGPD).

    Roda com o usuário DONO (a API não tem DELETE em users): o agendamento entra com a etapa de
    retenção. Sessões e tokens caem em cascata; a auditoria fica com user_id nulo (ON DELETE SET NULL).
    """
    cutoff = utcnow() - timedelta(days=grace_days)
    result = await owner_session.execute(
        delete(User)
        .where(User.deleted_at.is_not(None), User.deleted_at < cutoff)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


MFA_EMAILS = {
    "enabled": (
        "mfa_enabled",
        "Verificação em duas etapas ativada no Sinalume",
        "A verificação em duas etapas foi ativada na sua conta, e as outras sessões foram encerradas.",
    ),
    "disabled": (
        "mfa_disabled",
        "Verificação em duas etapas desativada no Sinalume",
        "A verificação em duas etapas foi desativada na sua conta, e as outras sessões foram encerradas.",
    ),
    "reset": (
        "mfa_reset",
        "Verificação em duas etapas removida no Sinalume",
        "A equipe do Sinalume removeu a verificação em duas etapas da sua conta, e todas as sessões foram"
        " encerradas.",
    ),
}


def mfa_changed_email(email: str, change: str, public_url: str) -> OutgoingEmail:
    """Aviso de mudança no MFA. Nunca leva o código, o segredo nem os códigos de recuperação."""
    kind, subject, first_line = MFA_EMAILS[change]
    return OutgoingEmail(
        to=email,
        kind=kind,
        subject=subject,
        body=(
            f"{first_line}\n"
            f"Se não foi você, redefina a senha agora em {public_url}/esqueci-a-senha e fale com a gente."
        ),
    )


def data_exported_email(email: str, when: datetime, public_url: str) -> OutgoingEmail:
    """Aviso de exportação. Nunca leva dado exportado, IP nem aparelho: só quando aconteceu."""
    quando = when.astimezone(BRASILIA).strftime("%d/%m/%Y às %H:%M")
    return OutgoingEmail(
        to=email,
        kind="data_exported",
        subject="Seus dados do Sinalume foram baixados",
        body=(
            f"Os dados da sua conta foram baixados em {quando} (horário de Brasília).\n"
            f"Se não foi você, entre em {public_url}/conta, saia de todos os aparelhos e troque a senha."
        ),
    )
