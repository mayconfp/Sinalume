"""Texto em português → glosa em Libras (vlibras-translator), com tempo verbal e alfabeto de glosa.

O texto é dado, nunca instrução: vai só para o tradutor por regras/neural, e a saída passa pelo
alfabeto dos nomes de sinais antes de sair da API.
"""

import logging
import time
import uuid
from dataclasses import dataclass

from src.core.config import Settings
from src.core.rate_limit import RateLimiter, enforce_route_limit
from src.errors.router import field_validation_error, service_unavailable_error
from src.ml.executor import InferenceBusy, InferenceExecutor, InferenceTimeout
from src.ml.registry import ModelRegistry
from src.module.gloss.normalize import normalize_tokens
from src.module.gloss.schemas import GlossMode, GlossOut
from src.module.gloss.tense import apply_marker, clause_markers, clause_text, split_clauses, tense_marker

logger = logging.getLogger("src.gloss")

BUSY_DETAIL = "Serviço ocupado, tente de novo"


def translate_sync(models: ModelRegistry, text: str, mode: GlossMode) -> list[str]:
    """Roda no executor. Frase a frase e, dentro da frase, oração a oração (tempo por oração)."""
    translator = models.translator
    tokens: list[str] = []
    with models.translator_lock:
        doc = translator._nlp(text)  # o mesmo spaCy do Translator (versão fixada; ver teste)
        for sent in doc.sents:
            if not sent.text.strip():
                continue
            clauses = split_clauses(sent)
            if len(clauses) == 1:
                gloss = translator.translate(sent.text, neural=(mode == "neural"))
                tokens.extend(apply_marker(str(gloss).split(), tense_marker(sent)))
                continue
            # Várias orações coordenadas: cada uma traduzida e marcada (tempo por oração).
            for clause, marker in zip(clauses, clause_markers(clauses), strict=True):
                text = clause_text(clause)
                if not text:
                    continue
                gloss = translator.translate(text, neural=(mode == "neural"))
                tokens.extend(apply_marker(str(gloss).split(), marker))
    return normalize_tokens(tokens, models.bundle_index)


@dataclass
class GlossService:
    settings: Settings
    models: ModelRegistry
    executor: InferenceExecutor
    limiter: RateLimiter
    ip: str

    @property
    def mode(self) -> GlossMode:
        mode = self.settings.GLOSS_DEFAULT_MODE
        if mode == "neural" and not self.models.neural_enabled:
            # A config já recusa isso no startup; aqui é a segunda barreira (modelos injetados).
            logger.error("GLOSS_DEFAULT_MODE=neural sem o modelo neural carregado")
            raise service_unavailable_error()
        return mode

    async def translate(self, text: str, user_id: uuid.UUID) -> GlossOut:
        if len(text) > self.settings.GLOSS_MAX_CHARS:
            raise field_validation_error("body", "texto", error_type="string_too_long")
        await enforce_route_limit(
            self.limiter, self.settings.GLOSS_RATE_LIMIT, [f"gloss:user:{user_id}", f"gloss:ip:{self.ip}"]
        )
        return await self.translate_text(text)

    async def translate_text(self, text: str) -> GlossOut:
        """Sem o rate limit da glosa: usado também pela rota encadeada do speech/ (que tem o próprio)."""
        mode = self.mode
        if not text.strip():
            return GlossOut(glosa="", tokens=[], modo=mode)
        started = time.perf_counter()
        try:
            tokens = await self.executor.run(
                translate_sync, self.models, text, mode, timeout=self.settings.GLOSS_TIMEOUT_SECONDS
            )
        except InferenceBusy:
            raise service_unavailable_error(BUSY_DETAIL) from None
        except InferenceTimeout:
            logger.warning("Glosa passou do tempo limite (%.1f s)", self.settings.GLOSS_TIMEOUT_SECONDS)
            raise service_unavailable_error() from None
        # Só tamanhos e tempo: nunca o texto nem a glosa. "tokens" aqui são palavras da glosa, não credenciais.
        logger.info(  # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
            "Glosa: %d caracteres -> %d tokens em %.0f ms (%s)",
            len(text), len(tokens), (time.perf_counter() - started) * 1000, mode,
        )
        return GlossOut(glosa=" ".join(tokens), tokens=tokens, modo=mode)
