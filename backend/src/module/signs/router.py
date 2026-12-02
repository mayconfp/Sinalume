"""Rotas do signs/: o tensor normalizado de um sinal no corpo bruto (docs/machine-learning.md).

O corpo só é lido depois da autenticação e do CSRF. O limite de bytes é do BodyLimitMiddleware
(SIGNS_ROUTES, com o tamanho exato do tensor).
"""

from fastapi import APIRouter, Request

from src.deps import CsrfDep, LoggedUserDep, SignsServiceDep
from src.module.signs.schemas import ClassificacaoOut

router = APIRouter(prefix="/signs", tags=["signs"])

TENSOR_BODY = {
    "requestBody": {
        "required": True,
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


@router.post("/classificar", response_model=ClassificacaoOut, openapi_extra=TENSOR_BODY)
async def classificar(request: Request, logged: LoggedUserDep, _: CsrfDep, service: SignsServiceDep) -> ClassificacaoOut:
    return await service.classificar(
        await request.body(), request.headers.get("content-type"), user_id=logged.ctx.user_id
    )
