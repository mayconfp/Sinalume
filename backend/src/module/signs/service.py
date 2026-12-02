"""Tensor normalizado de um sinal → o sinal reconhecido (docs/machine-learning.md).

O corpo é binário, de tamanho exato: um cabeçalho fixo e N_QUADROS × N_ATRIBUTOS valores float32
little-endian, já normalizados no navegador. Nunca imagem, quadro ou coordenada crua. O tensor só existe
em memória durante a requisição: nada vai para disco, banco, log ou LLM. O log registra só o resultado
(reconhecido ou não) e o tempo.
"""

import logging
import struct
import time
import uuid
from dataclasses import dataclass

import numpy as np

from src.core.config import Settings
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import (
    payload_too_large_error,
    service_unavailable_error,
    unsupported_media_type_error,
    validation_error,
)
from src.ml.executor import InferenceBusy, InferenceExecutor, InferenceTimeout
from src.ml.registry import ModelRegistry
from src.module.signs.gru import Classificador
from src.module.signs.schemas import Candidato, ClassificacaoOut

logger = logging.getLogger("src.signs")

CONTENT_TYPE = "application/octet-stream"
MAGICO = b"SGN1"
CABECALHO = struct.Struct("<4sHHHH")
"""Mágico, versão da normalização, versão do rosto, quadros e atributos (little-endian)."""
VALOR_MAX = 50.0
"""Nenhum atributo normalizado passa disso; fora, a normalização do cliente está errada."""
BUSY_DETAIL = "Muitas classificações ao mesmo tempo. Tente de novo em instantes."


def tamanho_do_corpo(n_quadros: int, n_atributos: int) -> int:
    return CABECALHO.size + n_quadros * n_atributos * 4


def decodificar(data: bytes, modelo: Classificador) -> np.ndarray:
    """Corpo → (n_quadros, n_atributos) float32, com tudo conferido. Levanta ValueError."""
    if len(data) != tamanho_do_corpo(modelo.n_quadros, modelo.n_atributos):
        raise ValueError("tamanho")
    magico, v_norm, v_rosto, n_quadros, n_atributos = CABECALHO.unpack_from(data)
    if magico != MAGICO:
        raise ValueError("formato")
    if (v_norm, v_rosto, n_quadros, n_atributos) != (
        modelo.versao_normalizacao, modelo.versao_rosto, modelo.n_quadros, modelo.n_atributos
    ):
        raise ValueError("versão")
    x = np.frombuffer(data, dtype="<f4", offset=CABECALHO.size).reshape(n_quadros, n_atributos)
    if not np.isfinite(x).all() or np.abs(x).max(initial=0.0) > VALOR_MAX:
        raise ValueError("valores")
    return x.astype(np.float32)


def classificar_sync(modelo: Classificador, x: np.ndarray) -> ClassificacaoOut:
    prev = modelo.prever(x)
    return ClassificacaoOut(
        sinal=prev.sinal, candidatos=[Candidato(sinal=s, probabilidade=p) for s, p in prev.top]
    )


@dataclass
class SignsService:
    settings: Settings
    models: ModelRegistry
    executor: InferenceExecutor
    limiter: RateLimiter
    ip: str

    async def classificar(self, data: bytes, content_type: str | None, user_id: uuid.UUID) -> ClassificacaoOut:
        await enforce_route_limit(
            self.limiter, self.settings.SIGNS_RATE_LIMIT, [f"signs:user:{user_id}", f"signs:ip:{self.ip}"]
        )
        await enforce_route_limit(
            self.limiter, self.settings.SIGNS_HOURLY_LIMIT, [f"signs-h:user:{user_id}", f"signs-h:ip:{self.ip}"]
        )
        modelo = self.models.signs
        if modelo is None:
            raise service_unavailable_error()
        if (content_type or "").split(";", 1)[0].strip().lower() != CONTENT_TYPE:
            raise unsupported_media_type_error()
        if len(data) > tamanho_do_corpo(modelo.n_quadros, modelo.n_atributos):
            raise payload_too_large_error()
        try:
            x = decodificar(data, modelo)
        except ValueError:
            raise validation_error("Sinal em formato inválido") from None

        started = time.perf_counter()
        try:
            out = await self.executor.run(
                classificar_sync, modelo, x, timeout=self.settings.SIGNS_TIMEOUT_SECONDS
            )
        except InferenceBusy:
            raise service_unavailable_error(BUSY_DETAIL) from None
        except InferenceTimeout:
            logger.warning("Classificação de sinal passou do tempo limite")
            raise service_unavailable_error() from None
        logger.info(
            "Sinal classificado: %s, em %.0f ms",
            "reconhecido" if out.sinal else "nenhum", (time.perf_counter() - started) * 1000,
        )
        return out
