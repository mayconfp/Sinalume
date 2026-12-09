"""Rotas do assistant/: uma pergunta ao assistente do guia de sinais. Finas: schema, dependências e
chamada ao service (docs/adr/011-assistente-com-agno.md)."""

from fastapi import APIRouter

from src.deps import AssistantServiceDep, CsrfDep, LoggedUserDep
from src.module.assistant.schemas import PerguntaIn, RespostaOut

router = APIRouter(prefix="/assistente", tags=["assistente"])


@router.post("/perguntar", response_model=RespostaOut)
async def perguntar(
    logged: LoggedUserDep, _: CsrfDep, service: AssistantServiceDep, data: PerguntaIn
) -> RespostaOut:
    return await service.perguntar(data.pergunta, user_id=logged.ctx.user_id)
