"""Dependências compartilhadas. Os routers importam só os aliases *Dep daqui.

SessionDep e CurrentUserDep entram com os passos db/ e auth/.
"""

from typing import Annotated

from fastapi import Depends, Request

from src.core.rate_limit import RateLimiter
from src.errors.router import service_unavailable_error
from src.ml.registry import ModelRegistry


def get_models(request: Request) -> ModelRegistry:
    models = getattr(request.app.state, "models", None)
    if models is None:
        raise service_unavailable_error("Modelos não carregados")
    return models


def get_rate_limiter(request: Request) -> RateLimiter:
    """Instância única do app, para limites mais estritos por rota (ex.: /auth/login)."""
    return request.app.state.rate_limiter


def get_csp_nonce(request: Request) -> str:
    return request.state.csp_nonce


ModelsDep = Annotated[ModelRegistry, Depends(get_models)]
RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
NonceDep = Annotated[str, Depends(get_csp_nonce)]
