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

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from limits import parse
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import Settings
from src.core.kv import KeyValueStore
from src.core.rate_limit import RateLimiter
from src.db.session import DatabaseSessionManager, set_user_context
from src.errors.router import (
    forbidden_error,
    not_found_error,
    service_unavailable_error,
    too_many_requests_error,
    unauthorized_error,
    validation_error,
)
from src.module.auth.model import (
    AuditEvent,
    AuthSession,
    OneTimeToken,
    RevokeReason,
    TokenPurpose,
    User,
    UserStatus,
)
from src.module.auth.schemas import (
    ChangePasswordIn,
    DeleteAccountIn,
    LoginIn,
    RegisterIn,
    ResetPasswordIn,
    SessionOut,
    UserOut,
)
from src.module.auth.security import (
    LoginThrottle,
    csrf_bound_to_session,
    deny_sessions,
    new_csrf_token,
    safe_next,
)
from src.util.crypto import Crypto, new_token
from src.util.email import OutgoingEmail
from src.util.jwt_utils import encode_access_token
from src.util.passwords import hash_password_async, password_policy_problem, verify_password_async
from src.util.timing import min_duration

logger = logging.getLogger("src.auth")

INVALID_LOGIN = "E-mail ou senha inválidos"
REGISTER_ACCEPTED = "Enviamos um e-mail para concluir o cadastro"
FORGOT_ACCEPTED = "Se o e-mail estiver cadastrado, enviaremos as instruções"
INVALID_LINK = "Link inválido ou expirado"
WRONG_PASSWORD = "Senha atual incorreta"

VERIFY_TOKEN_TTL = timedelta(hours=24)
RESET_TOKEN_TTL = timedelta(minutes=15)

LOOKUP_BY_EMAIL = text("SELECT user_id, password_hash, status FROM public.auth_lookup_by_email(:email_hmac)")
ROTATE_REFRESH = text(
    "SELECT outcome, user_id, session_id, family_id, role"
    " FROM public.auth_rotate_refresh(:token_hmac, :new_token_hmac, :new_expires_at)"
)
CONSUME_TOKEN = text("SELECT public.auth_consume_token(:token_hmac, :purpose)")
RECORD_EVENT = text("SELECT public.auth_record_event(:user_id, :action, :request_id, :ip_hmac)")


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class AuthContext:
    user_id: uuid.UUID
    session_id: uuid.UUID  # família do refresh (sid do JWT)
    role: str


@dataclass(frozen=True)
class IssuedSession:
    access_token: str
    refresh_token: str
    csrf_token: str
    next: str = "/"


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

    def _issue(self, user_id: uuid.UUID, family_id: uuid.UUID, role: str, refresh_token: str) -> IssuedSession:
        access = encode_access_token(
            secret=self.settings.JWT_SECRET_KEY.get_secret_value(),
            issuer=self.settings.JWT_ISSUER,
            audience=self.settings.JWT_AUDIENCE,
            ttl=self.access_ttl,
            user_id=user_id,
            session_id=family_id,
            role=role,
        )
        csrf = new_csrf_token(self.settings.CSRF_SECRET_KEY.get_secret_value(), family_id)
        return IssuedSession(access_token=access, refresh_token=refresh_token, csrf_token=csrf)

    async def _insert_session(
        self, session: AsyncSession, user_id: uuid.UUID, family_id: uuid.UUID, refresh_token: str
    ) -> None:
        now = utcnow()
        await session.execute(
            insert(AuthSession).values(
                user_id=user_id,
                family_id=family_id,
                token_hmac=self.crypto.token_hmac(refresh_token),
                expires_at=now + self.refresh_ttl,
                last_used_at=now,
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

    async def login(self, data: LoginIn) -> IssuedSession:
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
            await self._insert_session(session, user_id, family_id, refresh_token)
            await self._audit(session, user_id, "login")
            role = user.role.value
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
        return self._issue(row.user_id, row.family_id, row.role, new_refresh)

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

    def me(self, user: User) -> UserOut:
        return UserOut(
            id=user.id,
            role=user.role,
            email=self.crypto.decrypt(user.email_encrypted),
            email_verified=user.email_verified_at is not None,
            created_at=user.created_at,
        )

    async def change_password(self, ctx: AuthContext, user: User, data: ChangePasswordIn) -> IssuedSession:
        await self._check_current_password(user, data.current_password)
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
        await self._check_current_password(user, data.password)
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
