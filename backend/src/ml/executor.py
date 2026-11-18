"""Executor próprio para a inferência (Whisper, tradutor), fora do event loop.

- Separado do threadpool padrão do AnyIO: uma transcrição longa não trava o resto da API.
- Fila limitada: com todos os workers ocupados, recusa na hora (`InferenceBusy`) em vez de enfileirar.
- Timeout por chamada (`InferenceTimeout`). Uma thread não pode ser interrompida em Python: no timeout
  a requisição responde, mas a tarefa termina em segundo plano. A vaga só é devolvida quando a thread
  termina, então tarefas presas não se acumulam além de `max_workers`.
"""

import asyncio
import functools
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

T = TypeVar("T")


class InferenceBusy(RuntimeError):
    """Todos os workers ocupados."""


class InferenceTimeout(RuntimeError):
    """A inferência passou do tempo limite."""


class InferenceExecutor:
    def __init__(self, max_workers: int) -> None:
        self.max_workers = max_workers
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ml")
        self._slots = threading.BoundedSemaphore(max_workers)

    async def run(self, func: Callable[..., T], *args: object, timeout: float) -> T:
        if not self._slots.acquire(blocking=False):
            raise InferenceBusy()

        def job() -> T:
            try:
                return func(*args)
            finally:
                self._slots.release()

        loop = asyncio.get_running_loop()
        try:
            future = loop.run_in_executor(self._pool, functools.partial(job))
        except BaseException:
            self._slots.release()
            raise
        # Depois de um timeout ninguém mais espera o resultado: consome a exceção para não virar
        # "exception was never retrieved" no log (que poderia citar dados do usuário).
        future.add_done_callback(lambda done: done.cancelled() or done.exception())
        try:
            # shield: o timeout cancela só a espera; a thread segue e devolve a vaga ao terminar.
            return await asyncio.wait_for(asyncio.shield(future), timeout=timeout)
        except TimeoutError:
            raise InferenceTimeout() from None

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
