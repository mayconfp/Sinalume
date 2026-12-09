"""Rotas do signs/: o tensor normalizado de um sinal no corpo bruto (docs/machine-learning.md), os pesos
para classificar no aparelho e o WebSocket da extração no servidor (docs/balanceamento.md).

O corpo só é lido depois da autenticação e do CSRF. O limite de bytes é do BodyLimitMiddleware
(SIGNS_ROUTES, com o tamanho exato do tensor).
"""

from fastapi import APIRouter, Request, Response, WebSocket

from src.deps import CsrfDep, LiveUserDep, LoggedUserDep, SignsLiveServiceDep, SignsServiceDep
from src.module.signs.schemas import ClassificacaoOut, VocabularioOut

router = APIRouter(prefix="/signs", tags=["signs"])

TENSOR_BODY = {
    "requestBody": {
        "required": True,
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


PESOS_RESPONSE = {
    200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}
}


@router.get("/pesos", response_class=Response, responses=PESOS_RESPONSE)
async def pesos(logged: LoggedUserDep, service: SignsServiceDep) -> Response:
    return Response(await service.pesos(logged.ctx.user_id), media_type="application/octet-stream")


@router.get("/vocabulario", response_model=VocabularioOut)
async def vocabulario(logged: LoggedUserDep, service: SignsServiceDep) -> VocabularioOut:
    return await service.vocabulario(logged.ctx.user_id)


@router.post("/classificar", response_model=ClassificacaoOut, openapi_extra=TENSOR_BODY)
async def classificar(request: Request, logged: LoggedUserDep, _: CsrfDep, service: SignsServiceDep) -> ClassificacaoOut:
    return await service.classificar(
        await request.body(), request.headers.get("content-type"), user_id=logged.ctx.user_id
    )


@router.websocket("/ao-vivo")
async def ao_vivo(websocket: WebSocket, usuario: LiveUserDep, service: SignsLiveServiceDep) -> None:
    await service.sessao(websocket, usuario)
