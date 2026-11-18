"""Tempo mínimo de resposta, contra enumeração por tempo (ver docs/adr/010-respostas-de-auth-em-tempo-constante.md).

Rotas que não podem revelar se um e-mail existe (cadastro, "esqueci a senha") respondem sempre
depois de um tempo mínimo fixo, maior que o caminho mais lento em condições normais: a diferença
de trabalho entre "existe" e "não existe" some dentro dele.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

logger = logging.getLogger("src.timing")


async def _wait_rest(started: float, seconds: float, label: str) -> None:
    elapsed = time.perf_counter() - started
    remaining = seconds - elapsed
    if remaining > 0:
        await asyncio.sleep(remaining)
    else:
        # Só o nome fixo da operação e o tempo: nenhum dado da requisição.
        logger.warning("%s passou do tempo mínimo: %.0f ms (mínimo %.0f ms)", label, elapsed * 1000, seconds * 1000)


@asynccontextmanager
async def min_duration(seconds: float, label: str) -> AsyncIterator[None]:
    """Garante que o bloco leve pelo menos `seconds`, tanto com sucesso quanto com erro.

    A espera é um `asyncio.sleep` (não ocupa CPU nem worker). Cancelamento (cliente desconectou,
    shutdown) não espera: não há resposta a disfarçar.
    """
    started = time.perf_counter()
    try:
        yield
    except asyncio.CancelledError:
        raise
    except BaseException:
        await _wait_rest(started, seconds, label)
        raise
    await _wait_rest(started, seconds, label)
