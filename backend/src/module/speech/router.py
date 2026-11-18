"""Rotas do speech/: áudio no corpo bruto (não multipart, que gravaria em disco acima de 1 MB).

O corpo só é lido depois da autenticação e do CSRF. O limite de bytes é do BodyLimitMiddleware
(SPEECH_MAX_BYTES para estas rotas). O front grava em WebM/Opus.
"""

from fastapi import APIRouter, Request

from src.deps import CsrfDep, LoggedUserDep, SpeechServiceDep
from src.module.speech.schemas import SpeechGlossOut, TranscriptionOut

router = APIRouter(prefix="/speech", tags=["speech"])

AUDIO_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            media: {"schema": {"type": "string", "format": "binary"}}
            for media in ("audio/webm", "audio/ogg", "audio/wav", "audio/mpeg", "audio/mp4")
        },
    }
}


@router.post("/transcribe", response_model=TranscriptionOut, openapi_extra=AUDIO_BODY)
async def transcribe(request: Request, logged: LoggedUserDep, _: CsrfDep, service: SpeechServiceDep) -> TranscriptionOut:
    return await service.transcribe(await request.body(), user_id=logged.ctx.user_id)


@router.post("/gloss", response_model=SpeechGlossOut, openapi_extra=AUDIO_BODY)
async def transcribe_and_gloss(
    request: Request, logged: LoggedUserDep, _: CsrfDep, service: SpeechServiceDep
) -> SpeechGlossOut:
    return await service.transcribe_and_gloss(await request.body(), user_id=logged.ctx.user_id)
