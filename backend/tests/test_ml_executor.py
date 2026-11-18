"""Executor de inferência: fila limitada, timeout e devolução da vaga (ver docs/ai-and-translation.md)."""

import asyncio
import threading

import pytest

from src.ml.executor import InferenceBusy, InferenceExecutor, InferenceTimeout


@pytest.fixture
def executor():
    pool = InferenceExecutor(max_workers=1)
    yield pool
    pool.shutdown()


async def test_roda_fora_do_event_loop(executor):
    loop_thread = threading.get_ident()
    worker_thread = await executor.run(threading.get_ident, timeout=5)
    assert worker_thread != loop_thread


async def test_cheio_recusa_na_hora_sem_enfileirar(executor):
    release = threading.Event()
    first = asyncio.create_task(executor.run(release.wait, 5, timeout=5))
    await asyncio.sleep(0.05)
    with pytest.raises(InferenceBusy):
        await executor.run(lambda: "não roda", timeout=5)
    release.set()
    assert await first is True


async def test_timeout_responde_e_a_vaga_volta_quando_a_thread_termina(executor):
    release = threading.Event()
    with pytest.raises(InferenceTimeout):
        await executor.run(release.wait, 5, timeout=0.1)
    # A thread ainda está presa: a vaga continua ocupada (tarefas presas não se acumulam).
    with pytest.raises(InferenceBusy):
        await executor.run(lambda: "não roda", timeout=5)
    release.set()
    for _ in range(50):
        await asyncio.sleep(0.02)
        try:
            assert await executor.run(lambda: "ok", timeout=5) == "ok"
            break
        except InferenceBusy:
            continue
    else:
        pytest.fail("a vaga não voltou depois que a thread terminou")


async def test_excecao_da_tarefa_chega_ao_chamador_e_libera_a_vaga(executor):
    def boom():
        raise ValueError("falhou")

    with pytest.raises(ValueError):
        await executor.run(boom, timeout=5)
    assert await executor.run(lambda: "ok", timeout=5) == "ok"
