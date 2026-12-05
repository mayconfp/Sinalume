"""Rotas do tts/: a frase em JSON, a voz em WAV. Sem JSON na saída, o contrato fica no `responses`."""

from fastapi import APIRouter, Response

from src.deps import CsrfDep, LoggedUserDep, TtsServiceDep
from src.module.tts.schemas import FalaIn

router = APIRouter(prefix="/tts", tags=["tts"])


@router.post(
    "/speak",
    response_class=Response,
    responses={200: {"content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def falar(payload: FalaIn, logged: LoggedUserDep, _: CsrfDep, service: TtsServiceDep) -> Response:
    audio = await service.falar(payload.texto, user_id=logged.ctx.user_id)
    return Response(content=audio, media_type="audio/wav")
