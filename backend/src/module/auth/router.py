"""Rotas do auth/. Finas: validação (schemas), dependências (*Dep) e cookies; regra no service.

Nenhuma rota recebe ou altera `role` (ver docs/architecture.md).
"""

import uuid

from fastapi import APIRouter, BackgroundTasks, Response, status

from src.deps import (
    AuthServiceDep,
    CsrfDep,
    CurrentUserDep,
    EmailSenderDep,
    LoggedUserDep,
    MfaTicketDep,
    OriginDep,
    RefreshCookieDep,
    RefreshCsrfDep,
    SettingsDep,
)
from src.module.auth.schemas import (
    AccountExportOut,
    ChangePasswordIn,
    DeleteAccountIn,
    ExportAccountIn,
    ForgotPasswordIn,
    LoginIn,
    LoginOut,
    MessageOut,
    MfaDisableIn,
    MfaEnableIn,
    MfaLoginIn,
    MfaRecoveryCodesIn,
    MfaRecoveryCodesOut,
    MfaSetupIn,
    MfaSetupOut,
    MfaStatusOut,
    RegisterIn,
    ResetPasswordIn,
    SessionOut,
    UserOut,
    VerifyEmailIn,
)
from src.module.auth.security import clear_mfa_cookie, clear_session_cookies, set_mfa_cookie, set_session_cookies
from src.module.auth.service import MFA_REQUIRED, AuthService, IssuedSession, MfaChallenge
from src.util.email import EmailSender, send_safely

router = APIRouter(prefix="/auth", tags=["auth"])


def _schedule_emails(background: BackgroundTasks, service: AuthService, sender: EmailSender) -> None:
    for message in service.pending_emails:
        background.add_task(send_safely, sender, message)


def _set_cookies(response: Response, issued: IssuedSession, settings) -> None:
    set_session_cookies(
        response,
        access_token=issued.access_token,
        access_max_age=settings.ACCESS_TOKEN_TTL_MINUTES * 60,
        refresh_token=issued.refresh_token,
        refresh_max_age=settings.REFRESH_TOKEN_TTL_DAYS * 86400,
        csrf_token=issued.csrf_token,
    )


@router.post("/register", status_code=status.HTTP_202_ACCEPTED, response_model=MessageOut)
async def register(
    data: RegisterIn, _: OriginDep, service: AuthServiceDep, sender: EmailSenderDep, background: BackgroundTasks
) -> MessageOut:
    detail = await service.register(data)
    _schedule_emails(background, service, sender)
    return MessageOut(detail=detail)


@router.post("/verify-email", response_model=MessageOut)
async def verify_email(data: VerifyEmailIn, _: OriginDep, service: AuthServiceDep) -> MessageOut:
    await service.verify_email(data.token)
    return MessageOut(detail="E-mail confirmado")


@router.post("/login", response_model=LoginOut)
async def login(
    data: LoginIn, _: OriginDep, service: AuthServiceDep, settings: SettingsDep, response: Response
) -> LoginOut:
    result = await service.login(data)
    if isinstance(result, MfaChallenge):
        set_mfa_cookie(response, result.ticket)
        return LoginOut(detail=MFA_REQUIRED, next=result.next, mfa_required=True)
    _set_cookies(response, result, settings)
    return LoginOut(detail="Login realizado", next=result.next)


@router.post("/login/mfa", response_model=LoginOut)
async def login_mfa(
    data: MfaLoginIn,
    _: OriginDep,
    ticket: MfaTicketDep,
    service: AuthServiceDep,
    settings: SettingsDep,
    response: Response,
) -> LoginOut:
    issued = await service.login_mfa(ticket, data)
    clear_mfa_cookie(response)
    _set_cookies(response, issued, settings)
    return LoginOut(detail="Login realizado", next=issued.next)


@router.post("/refresh", response_model=MessageOut)
async def refresh(
    _: OriginDep,
    refresh_token: RefreshCookieDep,
    csrf_token: RefreshCsrfDep,
    service: AuthServiceDep,
    settings: SettingsDep,
    response: Response,
) -> MessageOut:
    issued = await service.refresh(refresh_token, csrf_token)
    _set_cookies(response, issued, settings)
    return MessageOut(detail="Sessão renovada")


@router.post("/logout", response_model=MessageOut)
async def logout(ctx: CurrentUserDep, _: CsrfDep, service: AuthServiceDep, response: Response) -> MessageOut:
    await service.logout(ctx)
    clear_session_cookies(response)
    return MessageOut(detail="Sessão encerrada")


@router.post("/logout-all", response_model=MessageOut)
async def logout_all(ctx: CurrentUserDep, _: CsrfDep, service: AuthServiceDep, response: Response) -> MessageOut:
    await service.logout_all(ctx)
    clear_session_cookies(response)
    return MessageOut(detail="Todas as sessões foram encerradas")


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED, response_model=MessageOut)
async def forgot_password(
    data: ForgotPasswordIn, _: OriginDep, service: AuthServiceDep, sender: EmailSenderDep, background: BackgroundTasks
) -> MessageOut:
    detail = await service.forgot_password(data.email)
    _schedule_emails(background, service, sender)
    return MessageOut(detail=detail)


@router.post("/password/reset", response_model=MessageOut)
async def reset_password(
    data: ResetPasswordIn, _: OriginDep, service: AuthServiceDep, sender: EmailSenderDep, background: BackgroundTasks
) -> MessageOut:
    await service.reset_password(data)
    _schedule_emails(background, service, sender)
    return MessageOut(detail="Senha alterada. Entre novamente")


@router.post("/password/change", response_model=MessageOut)
async def change_password(
    data: ChangePasswordIn,
    logged: LoggedUserDep,
    _: CsrfDep,
    service: AuthServiceDep,
    sender: EmailSenderDep,
    settings: SettingsDep,
    background: BackgroundTasks,
    response: Response,
) -> MessageOut:
    issued = await service.change_password(logged.ctx, logged.user, data)
    _set_cookies(response, issued, settings)
    _schedule_emails(background, service, sender)
    return MessageOut(detail="Senha alterada")


@router.get("/me", response_model=UserOut)
async def me(logged: LoggedUserDep, service: AuthServiceDep) -> UserOut:
    return await service.me(logged.user)


@router.get("/mfa", response_model=MfaStatusOut)
async def mfa_status(logged: LoggedUserDep, service: AuthServiceDep) -> MfaStatusOut:
    return await service.mfa_status(logged.ctx)


@router.post("/mfa/setup", response_model=MfaSetupOut)
async def mfa_setup(data: MfaSetupIn, logged: LoggedUserDep, _: CsrfDep, service: AuthServiceDep) -> MfaSetupOut:
    return await service.mfa_setup(logged.ctx, logged.user, data)


@router.post("/mfa/enable", response_model=MfaRecoveryCodesOut)
async def mfa_enable(
    data: MfaEnableIn,
    logged: LoggedUserDep,
    _: CsrfDep,
    service: AuthServiceDep,
    sender: EmailSenderDep,
    settings: SettingsDep,
    background: BackgroundTasks,
    response: Response,
) -> MfaRecoveryCodesOut:
    enabled = await service.mfa_enable(logged.ctx, logged.user, data)
    _set_cookies(response, enabled.issued, settings)
    _schedule_emails(background, service, sender)
    return MfaRecoveryCodesOut(
        detail="Verificação em duas etapas ativada", recovery_codes=enabled.recovery_codes
    )


@router.post("/mfa/disable", response_model=MessageOut)
async def mfa_disable(
    data: MfaDisableIn,
    logged: LoggedUserDep,
    _: CsrfDep,
    service: AuthServiceDep,
    sender: EmailSenderDep,
    settings: SettingsDep,
    background: BackgroundTasks,
    response: Response,
) -> MessageOut:
    issued = await service.mfa_disable(logged.ctx, logged.user, data)
    _set_cookies(response, issued, settings)
    _schedule_emails(background, service, sender)
    return MessageOut(detail="Verificação em duas etapas desativada")


@router.post("/mfa/recovery-codes", response_model=MfaRecoveryCodesOut)
async def mfa_recovery_codes(
    data: MfaRecoveryCodesIn, logged: LoggedUserDep, _: CsrfDep, service: AuthServiceDep
) -> MfaRecoveryCodesOut:
    codes = await service.mfa_regenerate_codes(logged.ctx, logged.user, data)
    return MfaRecoveryCodesOut(detail="Códigos novos gerados; os antigos deixaram de valer", recovery_codes=codes)


@router.post("/account/export", response_model=AccountExportOut)
async def export_account(
    data: ExportAccountIn,
    logged: LoggedUserDep,
    _: CsrfDep,
    service: AuthServiceDep,
    sender: EmailSenderDep,
    background: BackgroundTasks,
    response: Response,
) -> AccountExportOut:
    exported = await service.export_account(logged.ctx, logged.user, data)
    response.headers["Content-Disposition"] = 'attachment; filename="sinalume-meus-dados.json"'
    _schedule_emails(background, service, sender)
    return exported


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(logged: LoggedUserDep, service: AuthServiceDep) -> list[SessionOut]:
    return await service.list_sessions(logged.ctx)


@router.delete("/sessions/{session_id}", response_model=MessageOut)
async def revoke_session(
    session_id: uuid.UUID, logged: LoggedUserDep, _: CsrfDep, service: AuthServiceDep
) -> MessageOut:
    await service.revoke_session(logged.ctx, session_id)
    return MessageOut(detail="Sessão encerrada")


@router.delete("/account", response_model=MessageOut)
async def delete_account(
    data: DeleteAccountIn, logged: LoggedUserDep, _: CsrfDep, service: AuthServiceDep, response: Response
) -> MessageOut:
    await service.delete_account(logged.ctx, logged.user, data)
    clear_session_cookies(response)
    return MessageOut(detail="Conta excluída")
