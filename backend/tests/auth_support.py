"""Helpers dos testes de auth (cadastro, verificação, login e leitura dos e-mails em memória)."""

import re
import uuid

import httpx
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from src.module.auth.security import ACCESS_COOKIE, CSRF_COOKIE, CSRF_HEADER, REFRESH_COOKIE
from src.util.email import MemoryEmailSender, OutgoingEmail
from tests.conftest import STRONG_PASSWORD

_TOKEN = re.compile(r"#token=([A-Za-z0-9_-]{16,128})")


def outbox(app: FastAPI) -> list[OutgoingEmail]:
    sender = app.state.email_sender
    assert isinstance(sender, MemoryEmailSender)
    return sender.outbox


def last_email(app: FastAPI, kind: str, to: str | None = None) -> OutgoingEmail:
    for message in reversed(outbox(app)):
        if message.kind == kind and (to is None or message.to == to):
            return message
    raise AssertionError(f"nenhum e-mail {kind}")


def token_from(message: OutgoingEmail) -> str:
    match = _TOKEN.search(message.body)
    assert match, "e-mail sem link com token"
    return match.group(1)


def unique_email(prefix: str = "pessoa") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@exemplo.com.br"


async def register(client: httpx.AsyncClient, email: str, password: str = STRONG_PASSWORD, **extra) -> httpx.Response:
    body = {"email": email, "password": password, "accept_terms": True, "adult_declaration": True, **extra}
    return await client.post("/auth/register", json=body)


async def verify(client: httpx.AsyncClient, app: FastAPI, email: str) -> httpx.Response:
    token = token_from(last_email(app, "verify_email", to=email))
    return await client.post("/auth/verify-email", json={"token": token})


async def login(client: httpx.AsyncClient, email: str, password: str = STRONG_PASSWORD, **extra) -> httpx.Response:
    return await client.post("/auth/login", json={"email": email, "password": password, **extra})


async def active_user(
    client: httpx.AsyncClient, app: FastAPI, email: str | None = None, password: str = STRONG_PASSWORD
) -> str:
    """Cadastra, verifica e faz login (cookies ficam no `client`). Devolve o e-mail."""
    email = email or unique_email()
    assert (await register(client, email, password)).status_code == 202
    assert (await verify(client, app, email)).status_code == 200
    response = await login(client, email, password)
    assert response.status_code == 200, response.text
    return email


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {CSRF_HEADER: client.cookies.get(CSRF_COOKIE) or ""}


def cookie(client: httpx.AsyncClient, name: str) -> str | None:
    for item in client.cookies.jar:
        if item.name == name:
            return item.value
    return None


def access_cookie(client: httpx.AsyncClient) -> str | None:
    return cookie(client, ACCESS_COOKIE)


def refresh_cookie(client: httpx.AsyncClient) -> str | None:
    return cookie(client, REFRESH_COOKIE)


def set_cookie(client: httpx.AsyncClient, name: str, value: str, path: str = "/") -> None:
    client.cookies.set(name, value, domain="testserver.local", path=path)


async def user_id_of(owner_engine: AsyncEngine, app: FastAPI, email: str) -> uuid.UUID:
    crypto = app.state.crypto
    async with owner_engine.connect() as conn:
        value = (
            await conn.execute(text("SELECT id FROM users WHERE email_hmac = :h"), {"h": crypto.email_hmac(email)})
        ).scalar_one()
    return value
