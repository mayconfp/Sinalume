"""Tempo mínimo de resposta (src/util/timing.py, ver docs/adr/010-respostas-de-auth-em-tempo-constante.md)."""

import asyncio
import logging
import time

import pytest
from pydantic import ValidationError

from src.util.timing import min_duration
from tests.conftest import make_settings

MINIMUM = 0.15
# O relógio do event loop pode disparar a espera até uma resolução de clock antes (~16 ms no Windows).
CLOCK_SLACK = 0.03


async def test_bloco_rapido_espera_ate_o_minimo():
    started = time.perf_counter()
    async with min_duration(MINIMUM, "teste.rapido"):
        pass
    assert time.perf_counter() - started >= MINIMUM - CLOCK_SLACK


async def test_bloco_lento_nao_espera_mais_e_avisa_sem_dado_do_usuario(caplog):
    caplog.set_level(logging.WARNING, logger="src.timing")
    email = "pessoa-secreta@exemplo.com"
    started = time.perf_counter()
    async with min_duration(0.05, "teste.lento"):
        await asyncio.sleep(0.2)
        result = email.upper()  # dado do usuário só dentro do bloco
    elapsed = time.perf_counter() - started
    assert result
    assert elapsed < 0.2 + 0.1  # sem espera extra depois de passar do mínimo
    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 1
    assert "teste.lento passou do tempo mínimo" in messages[0]
    assert email not in messages[0] and email.upper() not in messages[0]


async def test_bloco_com_erro_tambem_espera_e_o_erro_sobe():
    started = time.perf_counter()
    with pytest.raises(ValueError, match="falhou"):
        async with min_duration(MINIMUM, "teste.erro"):
            raise ValueError("falhou")
    assert time.perf_counter() - started >= MINIMUM - CLOCK_SLACK


async def test_cancelamento_nao_espera():
    entered = asyncio.Event()

    async def work() -> None:
        async with min_duration(5.0, "teste.cancelado"):
            entered.set()
            await asyncio.sleep(10)

    task = asyncio.create_task(work())
    await entered.wait()
    started = time.perf_counter()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.perf_counter() - started < 1.0


def test_tempo_minimo_padrao_e_limites():
    assert make_settings().AUTH_MIN_RESPONSE_MS == 400
    for value in (0, 99, 2_001):
        with pytest.raises(ValidationError, match="AUTH_MIN_RESPONSE_MS"):
            make_settings(AUTH_MIN_RESPONSE_MS=value)
