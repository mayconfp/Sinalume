"""Erros padronizados da API.

As rotas e services lançam erros só por estas funções (`raise not_found_error()`).
Nenhuma resposta expõe stack trace, mensagem de exceção ou o valor enviado pelo usuário.
"""

import logging
import re

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("src.errors")

INTERNAL_ERROR_DETAIL = "Erro interno"
# Só nomes simples de campo voltam no `loc` do 422. Chaves enviadas pelo usuário
# (ex.: um campo extra chamado "<script>") viram "*". Regex ancorada e linear.
_SAFE_LOC = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def validation_error(detail: str = "Dados inválidos") -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def unauthorized_error(detail: str = "Não autenticado") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


def forbidden_error(detail: str = "Acesso negado") -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def not_found_error(detail: str = "Recurso não encontrado") -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def conflict_error(detail: str = "Conflito com o estado atual do recurso") -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def payload_too_large_error(detail: str = "Corpo da requisição muito grande") -> HTTPException:
    return HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=detail)


def unsupported_media_type_error(detail: str = "Formato não suportado") -> HTTPException:
    return HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=detail)


def field_validation_error(*loc: str | int, error_type: str = "value_error") -> RequestValidationError:
    """422 no mesmo formato do validador do Pydantic, para limites conferidos fora do schema
    (ex.: um limite que vem da configuração). Sem o valor enviado."""
    return RequestValidationError([{"loc": loc, "type": error_type}])


def too_many_requests_error(
    detail: str = "Muitas requisições. Tente mais tarde", retry_after: int | None = None
) -> HTTPException:
    headers = {"Retry-After": str(max(1, retry_after))} if retry_after else None
    return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail, headers=headers)


def service_unavailable_error(detail: str = "Serviço indisponível") -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)


def internal_error_body(request_id: str | None) -> dict[str, str | None]:
    return {"detail": INTERNAL_ERROR_DETAIL, "request_id": request_id}


def _safe_loc(loc: tuple) -> list[str | int]:
    safe: list[str | int] = []
    for part in loc:
        if isinstance(part, int):
            safe.append(part)
        elif isinstance(part, str) and _SAFE_LOC.fullmatch(part):
            safe.append(part)
        else:
            safe.append("*")
    return safe


async def _validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # O 422 padrão do FastAPI devolve `input` (o valor enviado) e `ctx`.
    # Aqui só local, tipo e mensagem genérica do Pydantic.
    errors = [
        {"loc": _safe_loc(tuple(err.get("loc", ()))), "type": str(err.get("type", "invalid"))}
        for err in exc.errors()[:20]
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": "Dados inválidos", "errors": errors},
    )


async def _store_unavailable_handler(request: Request, exc: Exception) -> JSONResponse:
    # Redis (força bruta/denylist) fora do ar: fail-closed, sem detalhe do erro.
    logger.error("Armazenamento de sessão indisponível: %s", type(exc).__name__)
    return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": "Serviço indisponível"})


def register_exception_handlers(app: FastAPI) -> None:
    """O 500 genérico fica no SecurityMiddleware e o 429/503 do rate limit no
    RateLimitMiddleware (ver main.py), para receberem os headers de segurança."""
    from src.core.kv import KeyValueUnavailableError

    app.add_exception_handler(RequestValidationError, _validation_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(KeyValueUnavailableError, _store_unavailable_handler)
