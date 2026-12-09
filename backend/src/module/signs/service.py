"""Tensor normalizado de um sinal → o sinal reconhecido (docs/machine-learning.md), os pesos para
classificar no aparelho e a extração no servidor quando o aparelho está lento
(docs/balanceamento.md).

No POST /signs/classificar, o corpo é binário, de tamanho exato: um cabeçalho fixo e N_QUADROS ×
N_ATRIBUTOS valores float32 little-endian, já normalizados no navegador. O tensor só existe em memória
durante a requisição: nada vai para disco, banco, log ou LLM. O log registra só o resultado (reconhecido ou
não) e o tempo.

No WebSocket /signs/ao-vivo, o quadro da câmera (JPEG reduzido, src/module/signs/ao_vivo.py) só existe na
memória enquanto é processado, na thread da sessão; volta só com os números do quadro. Nada da imagem vai
para disco, banco ou log: o log registra só abrir e fechar a sessão, os quadros por segundo e as recusas.
"""

import asyncio
import logging
import math
import struct
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from fastapi import HTTPException, WebSocket, WebSocketDisconnect

from src.core.config import Settings
from src.core.kv import KeyValueStore
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import (
    not_found_error,
    payload_too_large_error,
    service_unavailable_error,
    unsupported_media_type_error,
    validation_error,
)
from src.ml.executor import InferenceBusy, InferenceExecutor, InferenceTimeout
from src.ml.registry import ModelRegistry
from src.module.signs import ao_vivo, pesos_web, vocabulario
from src.module.signs.ao_vivo import MAX_BYTES_QUADRO, Capacidade, Fechamento, QuadroInvalido
from src.module.signs.gru import Classificador
from src.module.signs.schemas import Candidato, ClassificacaoOut, VocabularioOut, sinal_out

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

    async def pesos(self, user_id: uuid.UUID) -> bytes:
        """Os pesos para classificar no aparelho. Só com o recurso ligado e com todas as
        licenças do modelo na lista fechada; senão, 404 e o navegador volta a mandar o tensor."""
        await enforce_route_limit(
            self.limiter, self.settings.SIGNS_WEIGHTS_RATE_LIMIT, [f"signs-w:user:{user_id}", f"signs-w:ip:{self.ip}"]
        )
        modelo = self.models.signs
        if not self.settings.SIGNS_BROWSER_ENABLED or modelo is None or not pesos_web.pode_ir_ao_navegador(modelo):
            raise not_found_error()
        dados = pesos_web.montar(modelo)
        logger.info("Pesos do classificador entregues ao navegador (%d bytes)", len(dados))
        return dados

    async def vocabulario(self, user_id: uuid.UUID) -> VocabularioOut:
        """Os sinais do modelo carregado e a glosa do avatar de cada um (guia "Sinais que eu reconheço")."""
        await enforce_route_limit(
            self.limiter, self.settings.SIGNS_VOCAB_RATE_LIMIT, [f"signs-v:user:{user_id}", f"signs-v:ip:{self.ip}"]
        )
        modelo = self.models.signs
        if modelo is None:
            raise service_unavailable_error()
        sinais = vocabulario.vocabulario(modelo, self.models.bundle_index)
        return VocabularioOut(sinais=[sinal_out(s.nome, s.avatar) for s in sinais])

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


# --- extração no servidor (docs/balanceamento.md) -----------------------------------------------------


@dataclass(frozen=True)
class UsuarioAoVivo:
    """Quem abriu o WebSocket (cookie de acesso válido, sessão não revogada, conta ativa)."""

    user_id: uuid.UUID
    expira_em: datetime


class _Fechar(Exception):
    def __init__(self, codigo: Fechamento) -> None:
        self.codigo = codigo


# Um quadro na thread da sessão: decodificar, extrair e montar a resposta. A imagem só existe aqui dentro.
def _processar(extrator: Any, dados: bytes, largura: int, altura: int, t_ms: float, ts: int) -> bytes:
    rgb = ao_vivo.decodificar(dados, largura, altura)
    return ao_vivo.codificar_resposta(t_ms, extrator.quadro(rgb, ts))


FOLGA_QUADROS = 5
"""Quadros acima do teto por segundo tolerados antes de fechar (o relógio da página oscila)."""
MIN_RESTANTE_S = 5
"""Token com menos que isso: a página renova a sessão antes de abrir."""
TRAVA_TTL_S = 30
"""Validade da trava de uma conexão por pessoa. Curta e renovada enquanto a conexão vive: se o processo cair
sem apagar a trava, a pessoa espera no máximo isso (antes, até a duração máxima da sessão)."""
RENOVAR_TRAVA_S = 10
"""De quanto em quanto tempo a conexão viva renova a trava (menos que TRAVA_TTL_S − SIGNS_LIVE_IDLE_SECONDS)."""


@dataclass
class SignsLiveService:
    settings: Settings
    models: ModelRegistry | None
    kv: KeyValueStore
    limiter: RateLimiter
    capacidade: Capacidade
    fabrica: Callable[[Mapping[str, bytes]], Any]
    ip: str

    async def sessao(self, ws: WebSocket, usuario: UsuarioAoVivo | None) -> None:
        # Origem conferida antes de aceitar (o WebSocket não tem CORS nem CSRF por header): de fora da lista,
        # a conexão é recusada no handshake.
        if ws.headers.get("origin") not in self.settings.CORS_ALLOWED_ORIGINS:
            logger.warning("Extração ao vivo recusada: origem")
            await ws.close(code=Fechamento.INVALIDO)
            return
        await ws.accept()
        try:
            chave = await self._admitir(usuario)
        except _Fechar as fim:
            logger.info("Extração ao vivo recusada (%d)", fim.codigo)
            await _fechar(ws, fim.codigo)
            return
        except Exception as exc:  # noqa: BLE001 - Redis fora do ar: fail-closed, a página fica no aparelho
            logger.error("Extração ao vivo indisponível: %s", type(exc).__name__)
            await _fechar(ws, Fechamento.INDISPONIVEL)
            return
        assert usuario is not None
        try:
            await self._executar(ws, usuario, chave)
        finally:
            self.capacidade.liberar()
            await self.kv.delete(chave)

    async def _admitir(self, usuario: UsuarioAoVivo | None) -> str:
        """Confere tudo antes de ocupar recursos. Devolve a chave da conexão única do usuário."""
        if usuario is None:
            raise _Fechar(Fechamento.SEM_SESSAO)
        try:
            await enforce_route_limit(
                self.limiter, self.settings.SIGNS_LIVE_RATE_LIMIT,
                [f"signs-live:user:{usuario.user_id}", f"signs-live:ip:{self.ip}"],
            )
        except HTTPException as exc:
            raise _Fechar(Fechamento.LIMITE if exc.status_code == 429 else Fechamento.INDISPONIVEL) from None
        if not self.settings.SIGNS_LIVE_ENABLED or self.models is None or self.models.mediapipe is None:
            raise _Fechar(Fechamento.INDISPONIVEL)
        restante = (usuario.expira_em - datetime.now(UTC)).total_seconds()
        if restante < MIN_RESTANTE_S:
            raise _Fechar(Fechamento.SEM_SESSAO)
        chave = f"signs-live:conexao:{usuario.user_id}"
        # Só quem recebe 1 é dono da conexão (atômico no Redis, vale entre os processos). O dono renova a
        # chave enquanto vive e a apaga ao sair; se o processo cair, ela vence em TRAVA_TTL_S.
        if await self.kv.incr(chave, TRAVA_TTL_S) != 1:
            raise _Fechar(Fechamento.JA_CONECTADO)
        if not self.capacidade.ocupar():
            await self.kv.delete(chave)
            raise _Fechar(Fechamento.INDISPONIVEL)
        return chave

    async def _executar(self, ws: WebSocket, usuario: UsuarioAoVivo, chave: str) -> None:
        s = self.settings
        assert self.models is not None and self.models.mediapipe is not None
        loop = asyncio.get_running_loop()
        # Uma thread por sessão: os quadros em ordem (o modo VIDEO exige) e sem ocupar o executor da API.
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="signs-live")
        extrator = None
        inicio = time.monotonic()
        quadros = 0
        processando = 0.0  # soma do tempo de decodificar e extrair, em s (só a média vai ao log)
        codigo = Fechamento.NORMAL
        try:
            extrator = await asyncio.wait_for(
                loop.run_in_executor(pool, self.fabrica, self.models.mediapipe), timeout=30
            )
            restante = (usuario.expira_em - datetime.now(UTC)).total_seconds()
            fim = inicio + min(restante, s.SIGNS_LIVE_MAX_SECONDS)
            ultimo_t = -math.inf
            renovada = time.monotonic()
            ts = -1
            chegadas: deque[float] = deque()
            while True:
                agora = time.monotonic()
                if agora >= fim:
                    raise _Fechar(Fechamento.EXPIROU)
                if agora - renovada >= RENOVAR_TRAVA_S:
                    await self.kv.set(chave, "1", TRAVA_TTL_S)
                    renovada = agora
                espera = min(s.SIGNS_LIVE_IDLE_SECONDS, fim - agora)
                try:
                    mensagem = await asyncio.wait_for(ws.receive(), timeout=espera)
                except TimeoutError:
                    raise _Fechar(Fechamento.OCIOSO if espera == s.SIGNS_LIVE_IDLE_SECONDS else Fechamento.EXPIROU)
                if mensagem["type"] == "websocket.disconnect":
                    codigo = Fechamento.NORMAL
                    return
                dados = mensagem.get("bytes")
                if dados is None:
                    raise _Fechar(Fechamento.INVALIDO)  # texto: o protocolo é só binário
                if len(dados) > MAX_BYTES_QUADRO:
                    raise _Fechar(Fechamento.GRANDE)
                agora = time.monotonic()
                chegadas.append(agora)
                while chegadas and chegadas[0] <= agora - 1.0:
                    chegadas.popleft()
                if len(chegadas) > s.SIGNS_LIVE_MAX_FPS + FOLGA_QUADROS:
                    raise _Fechar(Fechamento.LIMITE)
                try:
                    t_ms, largura, altura = ao_vivo.ler_cabecalho(dados)
                except QuadroInvalido:
                    raise _Fechar(Fechamento.INVALIDO) from None
                if t_ms <= ultimo_t:
                    raise _Fechar(Fechamento.INVALIDO)
                ultimo_t = t_ms
                ts = max(int(t_ms), ts + 1)  # o modo VIDEO exige ms inteiro estritamente crescente
                antes = time.monotonic()
                tarefa = loop.run_in_executor(pool, _processar, extrator, dados, largura, altura, t_ms, ts)
                del dados, mensagem
                try:
                    resposta = await asyncio.wait_for(tarefa, timeout=s.SIGNS_LIVE_FRAME_TIMEOUT_SECONDS)
                except QuadroInvalido:
                    raise _Fechar(Fechamento.INVALIDO) from None
                except TimeoutError:
                    logger.warning("Extração ao vivo: quadro passou do tempo limite")
                    raise _Fechar(Fechamento.INTERNO) from None
                processando += time.monotonic() - antes
                await ws.send_bytes(resposta)
                quadros += 1
        except _Fechar as fim_sessao:
            codigo = fim_sessao.codigo
            await _fechar(ws, codigo)
        except WebSocketDisconnect:
            codigo = Fechamento.NORMAL
        except Exception as exc:  # noqa: BLE001 - erro do MediaPipe ou do OpenCV: só o tipo vai ao log
            logger.error("Extração ao vivo falhou: %s", type(exc).__name__)
            codigo = Fechamento.INTERNO
            await _fechar(ws, codigo)
        finally:
            duracao = time.monotonic() - inicio
            logger.info(
                "Extração ao vivo encerrada (%d): %d quadros em %.0f s (%.1f por segundo, %.0f ms por quadro)",
                codigo, quadros, duracao, quadros / duracao if duracao > 0 else 0.0,
                1000 * processando / quadros if quadros > 0 else 0.0,
            )
            if extrator is not None:
                fechar = loop.run_in_executor(pool, extrator.close)
                try:
                    await asyncio.wait_for(fechar, timeout=10)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Extração ao vivo: modelos não fecharam (%s)", type(exc).__name__)
            pool.shutdown(wait=False, cancel_futures=True)


async def _fechar(ws: WebSocket, codigo: int) -> None:
    try:
        await ws.close(code=codigo)
    except (RuntimeError, WebSocketDisconnect):
        pass  # a página já fechou
