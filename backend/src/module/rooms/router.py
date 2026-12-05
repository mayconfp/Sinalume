"""Rotas do rooms/ (videochamada com convite). Finas: schema, dependências e chamada ao service."""

import uuid

from fastapi import APIRouter, Request, status

from src.deps import CsrfDep, LoggedUserDep, RoomsServiceDep
from src.module.rooms.schemas import AcceptOut, CallOut, InviteAcceptIn, InviteOut, TokenOut

router = APIRouter(tags=["rooms"])


@router.post("/rooms", response_model=CallOut, status_code=status.HTTP_201_CREATED)
async def create_call(logged: LoggedUserDep, _: CsrfDep, service: RoomsServiceDep) -> CallOut:
    return await service.create(logged.ctx.user_id)


@router.post("/rooms/invites/accept", response_model=AcceptOut)
async def accept_invite(
    logged: LoggedUserDep, _: CsrfDep, service: RoomsServiceDep, data: InviteAcceptIn
) -> AcceptOut:
    return await service.accept(data.token, logged.ctx.user_id)


@router.get("/rooms/{call_id}", response_model=CallOut)
async def get_call(call_id: uuid.UUID, logged: LoggedUserDep, service: RoomsServiceDep) -> CallOut:
    return await service.get(call_id, logged.ctx.user_id)


@router.post("/rooms/{call_id}/invites", response_model=InviteOut, status_code=status.HTTP_201_CREATED)
async def create_invite(
    call_id: uuid.UUID, logged: LoggedUserDep, _: CsrfDep, service: RoomsServiceDep
) -> InviteOut:
    return await service.invite(call_id, logged.ctx.user_id)


@router.post("/rooms/{call_id}/token", response_model=TokenOut)
async def call_token(call_id: uuid.UUID, logged: LoggedUserDep, _: CsrfDep, service: RoomsServiceDep) -> TokenOut:
    return await service.token(call_id, logged.ctx.user_id)


@router.post("/rooms/{call_id}/end", response_model=CallOut)
async def end_call(call_id: uuid.UUID, logged: LoggedUserDep, _: CsrfDep, service: RoomsServiceDep) -> CallOut:
    return await service.end(call_id, logged.ctx.user_id)


@router.post("/livekit/webhook", status_code=status.HTTP_204_NO_CONTENT)
async def livekit_webhook(request: Request, service: RoomsServiceDep) -> None:
    # Sem cookie nem CSRF: quem chama é o LiveKit. Vale só a assinatura (conferida no service).
    # O corpo bruto é necessário para conferir o SHA-256; o limite de tamanho é o do middleware.
    await service.webhook(await request.body(), request.headers.get("authorization"))
