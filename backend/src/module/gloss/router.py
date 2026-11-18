"""Rotas do gloss/: texto em português → glosa. Finas: schema, dependências e chamada ao service."""

from fastapi import APIRouter

from src.deps import CsrfDep, GlossServiceDep, LoggedUserDep
from src.module.gloss.schemas import GlossIn, GlossOut

router = APIRouter(prefix="/gloss", tags=["gloss"])


@router.post("/translate", response_model=GlossOut)
async def translate(logged: LoggedUserDep, _: CsrfDep, service: GlossServiceDep, data: GlossIn) -> GlossOut:
    return await service.translate(data.texto, user_id=logged.ctx.user_id)
