"""Rotas do translation/: glosa → frase. Finas: schema, dependências e chamada ao service."""

from fastapi import APIRouter

from src.deps import CsrfDep, LoggedUserDep, TranslationServiceDep
from src.module.translation.schemas import TranslationIn, TranslationOut

router = APIRouter(prefix="/translation", tags=["translation"])


@router.post("/sentence", response_model=TranslationOut)
async def sentence(
    logged: LoggedUserDep, _: CsrfDep, service: TranslationServiceDep, data: TranslationIn
) -> TranslationOut:
    return await service.sentence(data.tokens, user_id=logged.ctx.user_id)
