"""E-mail transacional.

- `SmtpEmailSender`: smtplib da biblioteca padrão, em thread. STARTTLS obrigatório em produção
  (validado no config). Em dev aponta para o Mailpit local (só 127.0.0.1).
- `MemoryEmailSender`: só nos testes; guarda os envios para os testes lerem os links.
- Destinatário, assunto, links e tokens nunca vão para o log: só o tipo do erro.
"""

import asyncio
import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

logger = logging.getLogger("src.email")


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    body: str
    kind: str  # rótulo sem dado pessoal (ex.: "verify_email"), usado só pelos testes


class EmailSender(Protocol):
    async def send(self, message: OutgoingEmail) -> None: ...


class MemoryEmailSender:
    def __init__(self) -> None:
        self.outbox: list[OutgoingEmail] = []

    async def send(self, message: OutgoingEmail) -> None:
        self.outbox.append(message)


class SmtpEmailSender:
    def __init__(
        self, *, host: str, port: int, sender: str, user: str, password: str, starttls: bool, timeout: int
    ) -> None:
        self.host, self.port, self.sender = host, port, sender
        self.user, self.password = user, password
        self.starttls, self.timeout = starttls, timeout

    def _send_sync(self, message: OutgoingEmail) -> None:
        email = EmailMessage()
        email["From"] = self.sender
        email["To"] = message.to
        email["Subject"] = message.subject
        email.set_content(message.body)
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
            if self.starttls:
                smtp.starttls(context=ssl.create_default_context())
            if self.user:
                smtp.login(self.user, self.password)
            smtp.send_message(email)

    async def send(self, message: OutgoingEmail) -> None:
        await asyncio.to_thread(self._send_sync, message)


async def send_safely(sender: EmailSender, message: OutgoingEmail) -> None:
    """Usado em background: falha de envio não derruba a resposta nem vaza dados no log."""
    try:
        await sender.send(message)
    except Exception as exc:  # noqa: BLE001
        logger.error("Falha ao enviar e-mail (%s): %s", message.kind, type(exc).__name__)
