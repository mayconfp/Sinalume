"""Dependências compartilhadas. Os routers importam só os aliases *Dep daqui.

- DatabaseDep: o DatabaseSessionManager do lifespan. Os services abrem as próprias transações
  (`db.session()` só para as funções SECURITY DEFINER; `db.user_session(id)` para tabelas com RLS).
- CurrentUserDep: cookie de access → JWT (HS256 fixo, iss/aud/exp) → denylist do sid. Sem banco.
- LoggedUserDep: CurrentUserDep + a conta carregada com RLS (ativa e não excluída).
- LlmClientDep / TranslationServiceDep: o cliente do LLM criado no lifespan (None se desligado).
- AssistantEngineDep / AssistantServiceDep: o motor do assistente (Agno) criado no lifespan (None se desligado).
- LiveKitDep / RoomsServiceDep: o acesso ao LiveKit criado no lifespan (None sem LIVEKIT_URL).
- CsrfDep: double submit ligado ao sid. OriginDep: CSRF de login (Origin/Referer no CORS).
- require_role(...): 403 se o papel não bater.
- LiveUserDep / SignsLiveServiceDep: o WebSocket /signs/ao-vivo. Mesma autenticação do LoggedUserDep
  (cookie, JWT, denylist, conta ativa), mas devolve None em vez de 401: o service aceita e fecha com o
  código que a página entende (renovar a sessão e tentar de novo).
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request, WebSocket

from src.core.config import Settings
from src.core.kv import KeyValueStore
from src.core.rate_limit import RateLimiter
from src.db.session import DatabaseSessionManager
from src.errors.router import forbidden_error, service_unavailable_error, unauthorized_error
from src.ml.executor import InferenceExecutor
from src.ml.registry import ModelRegistry
from src.module.auth.model import User, UserRole, UserStatus
from src.module.auth.security import (
    ACCESS_COOKIE,
    MFA_COOKIE,
    REFRESH_COOKIE,
    client_ip,
    csrf_bound_to_session,
    csrf_double_submit_ok,
    is_session_denied,
    origin_allowed,
    read_cookie,
)
from src.module.auth.service import AuthContext, AuthService, RequestInfo
from src.module.gloss.service import GlossService
from src.module.rooms.livekit import LiveKitGateway
from src.module.rooms.service import RoomsService
from src.module.signs.service import SignsLiveService, SignsService, UsuarioAoVivo
from src.module.speech.remote import RemoteTranscriber
from src.module.speech.service import SpeechService
from src.module.assistant.agent import MotorDoAssistente
from src.module.assistant.service import AssistantService
from src.module.translation.llm import LlmClient
from src.module.tts.service import TtsService
from src.module.translation.service import TranslationService
from src.util.crypto import Crypto
from src.util.email import EmailSender
from src.util.jwt_utils import AccessClaims, InvalidAccessToken, decode_access_token


def get_models(request: Request) -> ModelRegistry:
    models = getattr(request.app.state, "models", None)
    if models is None:
        raise service_unavailable_error("Modelos não carregados")
    return models


def get_ml_executor(request: Request) -> InferenceExecutor:
    executor = getattr(request.app.state, "ml_executor", None)
    if executor is None:
        raise service_unavailable_error()
    return executor


def get_rate_limiter(request: Request) -> RateLimiter:
    """Instância única do app, para limites mais estritos por rota (ex.: /auth/login)."""
    return request.app.state.rate_limiter


def get_csp_nonce(request: Request) -> str:
    return request.state.csp_nonce


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> DatabaseSessionManager:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise service_unavailable_error()
    return db


def get_kv(request: Request) -> KeyValueStore:
    return request.app.state.kv


def get_crypto(request: Request) -> Crypto:
    crypto = getattr(request.app.state, "crypto", None)
    if crypto is None:
        raise service_unavailable_error()
    return crypto


def get_email_sender(request: Request) -> EmailSender:
    return request.app.state.email_sender


ModelsDep = Annotated[ModelRegistry, Depends(get_models)]
MLExecutorDep = Annotated[InferenceExecutor, Depends(get_ml_executor)]
RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
NonceDep = Annotated[str, Depends(get_csp_nonce)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DatabaseDep = Annotated[DatabaseSessionManager, Depends(get_database)]
KeyValueDep = Annotated[KeyValueStore, Depends(get_kv)]
CryptoDep = Annotated[Crypto, Depends(get_crypto)]
EmailSenderDep = Annotated[EmailSender, Depends(get_email_sender)]


def get_auth_service(
    request: Request, settings: SettingsDep, db: DatabaseDep, kv: KeyValueDep, crypto: CryptoDep,
    limiter: RateLimiterDep,
) -> AuthService:
    info = RequestInfo(ip=client_ip(request), request_id=getattr(request.state, "request_id", None))
    return AuthService(settings=settings, db=db, kv=kv, crypto=crypto, limiter=limiter, info=info)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def get_gloss_service(
    request: Request, settings: SettingsDep, models: ModelsDep, executor: MLExecutorDep, limiter: RateLimiterDep
) -> GlossService:
    return GlossService(settings=settings, models=models, executor=executor, limiter=limiter, ip=client_ip(request))


GlossServiceDep = Annotated[GlossService, Depends(get_gloss_service)]


def get_remote_transcriber(request: Request) -> RemoteTranscriber | None:
    """None no modo local (o padrão): a transcrição usa o Whisper carregado no registry."""
    return getattr(request.app.state, "transcriber", None)


RemoteTranscriberDep = Annotated[RemoteTranscriber | None, Depends(get_remote_transcriber)]


def get_speech_service(
    request: Request,
    settings: SettingsDep,
    models: ModelsDep,
    executor: MLExecutorDep,
    limiter: RateLimiterDep,
    gloss: GlossServiceDep,
    remote: RemoteTranscriberDep,
) -> SpeechService:
    return SpeechService(
        settings=settings,
        models=models,
        executor=executor,
        limiter=limiter,
        gloss=gloss,
        ip=client_ip(request),
        remote=remote,
    )


SpeechServiceDep = Annotated[SpeechService, Depends(get_speech_service)]


def get_signs_service(
    request: Request, settings: SettingsDep, models: ModelsDep, executor: MLExecutorDep, limiter: RateLimiterDep
) -> SignsService:
    return SignsService(settings=settings, models=models, executor=executor, limiter=limiter, ip=client_ip(request))


SignsServiceDep = Annotated[SignsService, Depends(get_signs_service)]


def get_tts_service(
    request: Request, settings: SettingsDep, models: ModelsDep, executor: MLExecutorDep, limiter: RateLimiterDep
) -> TtsService:
    return TtsService(settings=settings, models=models, executor=executor, limiter=limiter, ip=client_ip(request))


TtsServiceDep = Annotated[TtsService, Depends(get_tts_service)]


def get_llm_client(request: Request) -> LlmClient | None:
    """None quando o LLM está desligado (sem LLM_PROVIDER): o service responde 503."""
    return getattr(request.app.state, "llm", None)


LlmClientDep = Annotated[LlmClient | None, Depends(get_llm_client)]


def get_translation_service(
    request: Request, settings: SettingsDep, llm: LlmClientDep, kv: KeyValueDep, limiter: RateLimiterDep
) -> TranslationService:
    return TranslationService(settings=settings, llm=llm, kv=kv, limiter=limiter, ip=client_ip(request))


TranslationServiceDep = Annotated[TranslationService, Depends(get_translation_service)]


def get_assistant_engine(request: Request) -> MotorDoAssistente | None:
    """None com o assistente desligado (ASSISTANT_ENABLED=false ou sem LLM): o service responde 503."""
    return getattr(request.app.state, "assistant", None)


AssistantEngineDep = Annotated[MotorDoAssistente | None, Depends(get_assistant_engine)]


def get_assistant_service(
    request: Request,
    settings: SettingsDep,
    motor: AssistantEngineDep,
    kv: KeyValueDep,
    limiter: RateLimiterDep,
    executor: MLExecutorDep,
) -> AssistantService:
    models = getattr(request.app.state, "models", None)
    return AssistantService(
        settings=settings,
        motor=motor,
        models=models,
        kv=kv,
        limiter=limiter,
        executor=executor,
        ip=client_ip(request),
    )


AssistantServiceDep = Annotated[AssistantService, Depends(get_assistant_service)]


def get_livekit(request: Request) -> LiveKitGateway | None:
    """None quando a chamada está desligada (sem LIVEKIT_URL): o service responde 503."""
    return getattr(request.app.state, "livekit", None)


LiveKitDep = Annotated[LiveKitGateway | None, Depends(get_livekit)]


def get_rooms_service(
    request: Request,
    settings: SettingsDep,
    db: DatabaseDep,
    crypto: CryptoDep,
    livekit: LiveKitDep,
    limiter: RateLimiterDep,
) -> RoomsService:
    return RoomsService(
        settings=settings, db=db, crypto=crypto, livekit=livekit, limiter=limiter, ip=client_ip(request)
    )


RoomsServiceDep = Annotated[RoomsService, Depends(get_rooms_service)]


async def _valid_claims(token: str | None, settings: Settings, kv: KeyValueStore) -> AccessClaims | None:
    if token is None:
        return None
    try:
        claims = decode_access_token(
            token,
            secret=settings.JWT_SECRET_KEY.get_secret_value(),
            issuer=settings.JWT_ISSUER,
            audience=settings.JWT_AUDIENCE,
        )
    except InvalidAccessToken:
        return None
    if claims.role not in {role.value for role in UserRole}:
        return None
    if await is_session_denied(kv, claims.session_id):
        return None
    return claims


async def get_current_user(request: Request, settings: SettingsDep, kv: KeyValueDep) -> AuthContext:
    claims = await _valid_claims(read_cookie(request, ACCESS_COOKIE), settings, kv)
    if claims is None:
        raise unauthorized_error()
    return AuthContext(user_id=claims.user_id, session_id=claims.session_id, role=claims.role, mfa=claims.mfa)


CurrentUserDep = Annotated[AuthContext, Depends(get_current_user)]


@dataclass(frozen=True)
class LoggedUser:
    ctx: AuthContext
    user: User


async def get_logged_user(ctx: CurrentUserDep, db: DatabaseDep) -> LoggedUser:
    async with db.user_session(ctx.user_id) as session:
        user = await session.get(User, ctx.user_id)
    if user is None or user.deleted_at is not None or user.status != UserStatus.ACTIVE:
        raise unauthorized_error()
    return LoggedUser(ctx=ctx, user=user)


LoggedUserDep = Annotated[LoggedUser, Depends(get_logged_user)]


async def get_live_user(websocket: WebSocket) -> UsuarioAoVivo | None:
    state = websocket.app.state
    claims = await _valid_claims(read_cookie(websocket, ACCESS_COOKIE), state.settings, state.kv)
    if claims is None or state.db is None:
        return None
    async with state.db.user_session(claims.user_id) as session:
        user = await session.get(User, claims.user_id)
    if user is None or user.deleted_at is not None or user.status != UserStatus.ACTIVE:
        return None
    return UsuarioAoVivo(user_id=claims.user_id, expira_em=claims.expires_at)


def get_signs_live_service(websocket: WebSocket) -> SignsLiveService:
    state = websocket.app.state
    return SignsLiveService(
        settings=state.settings,
        models=state.models,
        kv=state.kv,
        limiter=state.rate_limiter,
        capacidade=state.signs_live,
        fabrica=state.signs_live_factory,
        ip=client_ip(websocket),
    )


LiveUserDep = Annotated[UsuarioAoVivo | None, Depends(get_live_user)]
SignsLiveServiceDep = Annotated[SignsLiveService, Depends(get_signs_live_service)]


def check_csrf(request: Request, ctx: CurrentUserDep, settings: SettingsDep) -> None:
    token = csrf_double_submit_ok(request)
    if token is None or not csrf_bound_to_session(settings.CSRF_SECRET_KEY.get_secret_value(), token, ctx.session_id):
        raise forbidden_error()


def check_origin(request: Request, settings: SettingsDep) -> None:
    if not origin_allowed(request, settings.CORS_ALLOWED_ORIGINS):
        raise forbidden_error()


def get_mfa_ticket(request: Request) -> str | None:
    return read_cookie(request, MFA_COOKIE)


def get_refresh_cookie(request: Request) -> str | None:
    return read_cookie(request, REFRESH_COOKIE)


def get_refresh_csrf(request: Request) -> str:
    """No refresh o access pode ter expirado: confere header = cookie aqui; o vínculo com a
    família é conferido no service, depois que o banco identifica o token."""
    token = csrf_double_submit_ok(request)
    if token is None:
        raise forbidden_error()
    return token


CsrfDep = Annotated[None, Depends(check_csrf)]
OriginDep = Annotated[None, Depends(check_origin)]
RefreshCookieDep = Annotated[str | None, Depends(get_refresh_cookie)]
MfaTicketDep = Annotated[str | None, Depends(get_mfa_ticket)]
RefreshCsrfDep = Annotated[str, Depends(get_refresh_csrf)]


MFA_NEEDED = "Ative a verificação em duas etapas e entre de novo para fazer isso"


def require_role(*roles: UserRole):
    """Rotas de ADMIN ou REVIEWER (sem USER na lista) exigem também uma sessão com segundo fator."""
    allowed = {role.value for role in roles}
    privileged = UserRole.USER.value not in allowed

    def _check(ctx: CurrentUserDep) -> AuthContext:
        if ctx.role not in allowed:
            raise forbidden_error()
        if privileged and not ctx.mfa:
            raise forbidden_error(MFA_NEEDED)
        return ctx

    return Depends(_check)
