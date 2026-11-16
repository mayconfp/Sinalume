"""Papéis sem rota HTTP (ver docs/architecture.md).

Os scripts rodam só contra o sinalume_test (DATABASE_TEST_MIGRATION_URL), nunca contra o banco de
desenvolvimento. Os hashes de senha são gerados aqui mesmo.
"""

import logging
import uuid
from pathlib import Path

import argon2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from scripts import hash_password as hash_password_script
from scripts import seed_admin as seed_admin_script
from scripts._owner_db import ScriptError, read_config
from scripts.seed_admin import CONFIG_NAMES, admin_hash_problem, seed_admin
from scripts.set_role import set_role
from src.main import create_app
from src.util.crypto import Crypto
from src.util.passwords import hash_password
from tests.auth_support import register, unique_email
from tests.conftest import TEST_DATABASE_MIGRATION_URL, make_settings, requires_db

FORBIDDEN_PATH_WORDS = ("admin", "promote", "role")


def _settings():
    return make_settings()


def _seed_config(email: str, password_hash: str) -> dict[str, str]:
    settings = _settings()
    return {
        "ADMIN_EMAIL": email,
        "ADMIN_PASSWORD_HASH": password_hash,
        "DATABASE_MIGRATION_URL": TEST_DATABASE_MIGRATION_URL,
        "HMAC_SECRET_KEY": settings.HMAC_SECRET_KEY.get_secret_value(),
        "FERNET_KEYS": settings.FERNET_KEYS.get_secret_value(),
    }


def _crypto() -> Crypto:
    settings = _settings()
    return Crypto(settings.HMAC_SECRET_KEY.get_secret_value(), settings.FERNET_KEYS.get_secret_value())


async def _one(engine, sql: str, **params):
    async with engine.connect() as conn:
        return (await conn.execute(text(sql), params)).one()


# --- Nenhuma rota mexe em papel -------------------------------------------------------------------


def _schema_property_names(schema: dict, components: dict, seen: set[str]) -> set[str]:
    names: set[str] = set()
    ref = schema.get("$ref")
    if ref:
        name = ref.rsplit("/", 1)[-1]
        if name in seen:
            return names
        seen.add(name)
        return _schema_property_names(components[name], components, seen)
    for key, value in schema.get("properties", {}).items():
        names.add(key)
        names |= _schema_property_names(value, components, seen)
    for combinator in ("allOf", "anyOf", "oneOf"):
        for item in schema.get(combinator, []):
            names |= _schema_property_names(item, components, seen)
    if "items" in schema:
        names |= _schema_property_names(schema["items"], components, seen)
    return names


def test_nenhuma_rota_recebe_role_nem_tem_caminho_de_admin():
    """Pela OpenAPI gerada (API pública do FastAPI), que lista todas as rotas incluídas."""
    spec = create_app(_settings()).openapi()
    components = spec.get("components", {}).get("schemas", {})
    register_body = spec["paths"]["/auth/register"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert {"email", "password"} <= _schema_property_names(register_body, components, set())  # controle
    for path, operations in spec["paths"].items():
        assert not any(word in path.lower() for word in FORBIDDEN_PATH_WORDS), path
        for method, operation in operations.items():
            names = {param["name"] for param in operation.get("parameters", [])}
            for content in operation.get("requestBody", {}).get("content", {}).values():
                names |= _schema_property_names(content["schema"], components, set())
            assert not any("role" in name.lower() for name in names), (method, path, names)


@requires_db
async def test_cadastro_com_role_da_422(auth_client):
    for role in ("ADMIN", "REVIEWER", "USER"):
        assert (await register(auth_client, unique_email(), role=role)).status_code == 422


@requires_db
async def test_api_nao_altera_nem_insere_role(app_engine, owner_engine, clean_db):
    user_id = uuid.uuid4()
    async with app_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
            await conn.execute(
                text(
                    "INSERT INTO users (id, email_hmac, email_encrypted, password_hash, status, terms_version,"
                    " terms_accepted_at, adult_declared_at, created_at, updated_at)"
                    " VALUES (:id, :h, 'x', 'x', 'ACTIVE', 't', now(), now(), now(), now())"
                ),
                {"id": user_id, "h": b"\x01" * 32},
            )
        for statement in (
            "UPDATE users SET role = 'ADMIN'",
            "INSERT INTO users (id, email_hmac, email_encrypted, password_hash, status, terms_version,"
            " terms_accepted_at, adult_declared_at, created_at, updated_at, role)"
            " VALUES (:id, :h, 'x', 'x', 'ACTIVE', 't', now(), now(), now(), now(), 'ADMIN')",
            "INSERT INTO users (id, email_hmac, email_encrypted, password_hash, status, terms_version,"
            " terms_accepted_at, adult_declared_at, created_at, updated_at, role)"
            " VALUES (:id, :h, 'x', 'x', 'ACTIVE', 't', now(), now(), now(), now(), 'REVIEWER')",
        ):
            async with conn.begin():
                await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
                with pytest.raises(DBAPIError, match="permission denied"):
                    await conn.execute(text(statement), {"id": user_id, "h": b"\x02" * 32})
                await conn.rollback()
    row = await _one(owner_engine, "SELECT role, count(*) OVER () AS n FROM users")
    assert (row.role, row.n) == ("USER", 1)


def test_settings_da_api_nao_tem_admin(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "admin@exemplo.com.br")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", "$argon2id$v=19$m=65536,t=3,p=4$abc$def")
    settings = _settings()
    assert not [name for name in type(settings).model_fields if name.startswith("ADMIN")]
    assert not hasattr(settings, "ADMIN_EMAIL") and not hasattr(settings, "ADMIN_PASSWORD_HASH")


# --- seed_admin -----------------------------------------------------------------------------------


def test_hash_do_admin_precisa_ser_argon2id_forte():
    strong = hash_password("senha-do-admin-gerada-no-teste")
    assert admin_hash_problem(strong) is None
    weak_id = argon2.PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("x")
    argon2i = argon2.PasswordHasher(type=argon2.Type.I).hash("x")
    for value in (
        "senha-em-texto-puro",
        "$2b$12$KIXQJ7S5u0b3y7Qy2s7m9eQ1d0v1oX6tY8Zl1hB2c3D4e5F6g7H8i",  # bcrypt
        argon2i,
        weak_id,
        "$argon2id$v=19$m=65536,t=3,p=4$nao-e-base64$lixo",
        "",
    ):
        assert admin_hash_problem(value) is not None, value


def test_seed_le_so_as_variaveis_dele(tmp_path: Path):
    password_hash = hash_password("senha-do-admin-gerada-no-teste")
    env_file = tmp_path / ".env"
    env_file.write_text(
        "JWT_SECRET_KEY=nao-deve-ser-lida\n"
        "DATABASE_URL=postgresql+asyncpg://sinalume_app:x@127.0.0.1/x\n"
        "ADMIN_EMAIL=admin@exemplo.com.br\n"
        f"ADMIN_PASSWORD_HASH='{password_hash}'\n",
        encoding="utf-8",
    )
    config = read_config(CONFIG_NAMES, env_file, environ={})
    assert set(config) == set(CONFIG_NAMES)
    assert "nao-deve-ser-lida" not in config.values()
    # O hash entre aspas simples (com `$`) chega intacto, byte a byte.
    assert config["ADMIN_PASSWORD_HASH"].encode() == password_hash.encode()


@requires_db
async def test_seed_admin_e_idempotente(owner_engine, clean_db):
    email = unique_email("admin")
    config = _seed_config(email, hash_password("senha-do-admin-gerada-no-teste"))
    assert await seed_admin(config) == "created"
    assert await seed_admin(config) == "unchanged"
    row = await _one(owner_engine, "SELECT role, status, email_verified_at IS NOT NULL AS ok, count(*) OVER () AS n FROM users")
    assert (row.role, row.status, row.ok, row.n) == ("ADMIN", "ACTIVE", True, 1)
    events = await _one(owner_engine, "SELECT count(*) AS n FROM audit_events WHERE action = 'admin_seeded'")
    assert events.n == 1


@requires_db
async def test_seed_admin_grava_o_email_igual_a_api(owner_engine, clean_db):
    email = unique_email("admin")
    await seed_admin(_seed_config(email, hash_password("senha-do-admin-gerada-no-teste")))
    crypto = _crypto()
    row = await _one(owner_engine, "SELECT email_hmac, email_encrypted FROM users")
    assert bytes(row.email_hmac) == crypto.email_hmac(email)
    assert crypto.decrypt(row.email_encrypted) == email


@requires_db
async def test_seed_admin_rotate_password_troca_revoga_e_audita(owner_engine, clean_db):
    email = unique_email("admin")
    await seed_admin(_seed_config(email, hash_password("senha-do-admin-gerada-no-teste")))
    user = await _one(owner_engine, "SELECT id FROM users")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO auth_sessions (id, user_id, family_id, token_hmac, expires_at, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :u, gen_random_uuid(), :h, now() + interval '1 day', now(), now())"
            ),
            {"u": user.id, "h": b"\x03" * 32},
        )
    new_hash = hash_password("outra-senha-do-admin-no-teste")
    assert await seed_admin(_seed_config(email, new_hash), rotate_password=True) == "rotated"
    row = await _one(owner_engine, "SELECT password_hash FROM users")
    assert row.password_hash == new_hash
    session = await _one(owner_engine, "SELECT revoked_at IS NOT NULL AS revoked, revoke_reason FROM auth_sessions")
    assert (session.revoked, session.revoke_reason) == (True, "admin")
    events = await _one(owner_engine, "SELECT count(*) AS n FROM audit_events WHERE action = 'admin_password_rotated'")
    assert events.n == 1


@requires_db
async def test_seed_admin_nao_promove_conta_existente(auth_client, owner_engine):
    email = unique_email()
    assert (await register(auth_client, email)).status_code == 202
    with pytest.raises(ScriptError, match="não é ADMIN"):
        await seed_admin(_seed_config(email, hash_password("senha-do-admin-gerada-no-teste")))
    assert (await _one(owner_engine, "SELECT role FROM users")).role == "USER"


@requires_db
async def test_seed_admin_recusa_url_que_nao_e_do_dono(clean_db):
    from tests.conftest import TEST_DATABASE_URL

    config = {**_seed_config(unique_email(), hash_password("senha-do-admin-gerada-no-teste")),
              "DATABASE_MIGRATION_URL": TEST_DATABASE_URL}
    with pytest.raises(ScriptError, match="não é o usuário dono"):
        await seed_admin(config)


@requires_db
def test_seed_admin_nao_poe_email_nem_hash_na_saida(tmp_path: Path, capsys, caplog, clean_db):
    caplog.set_level(logging.DEBUG)
    email = unique_email("admin")
    password_hash = hash_password("senha-do-admin-gerada-no-teste")
    env_file = tmp_path / ".env"
    lines = [f"{name}='{value}'" for name, value in _seed_config(email, password_hash).items()]
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert seed_admin_script.main([], env_file=env_file) == 0
    assert seed_admin_script.main([], env_file=env_file) == 0
    output = capsys.readouterr()
    everything = output.out + output.err + caplog.text
    assert email not in everything and password_hash not in everything
    assert "$argon2" not in everything


def test_seed_admin_sem_variaveis_falha_sem_conectar(tmp_path: Path, capsys):
    assert seed_admin_script.main([], env_file=tmp_path / "nao-existe.env") == 2
    assert "variáveis ausentes" in capsys.readouterr().err


# --- set_role -------------------------------------------------------------------------------------


async def _seed_plain_user(owner_engine, email: str, role: str = "USER") -> uuid.UUID:
    crypto = _crypto()
    user_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (id, email_hmac, email_encrypted, password_hash, role, status, terms_version,"
                " terms_accepted_at, adult_declared_at, created_at, updated_at)"
                " VALUES (:id, :h, :e, 'x', :role, 'ACTIVE', 't', now(), now(), now(), now())"
            ),
            {"id": user_id, "h": crypto.email_hmac(email), "e": crypto.encrypt(email), "role": role},
        )
        await conn.execute(
            text(
                "INSERT INTO auth_sessions (id, user_id, family_id, token_hmac, expires_at, created_at, updated_at)"
                " VALUES (gen_random_uuid(), :u, gen_random_uuid(), :h, now() + interval '1 day', now(), now())"
            ),
            {"u": user_id, "h": uuid.uuid4().bytes * 2},
        )
    return user_id


def _role_config() -> dict[str, str]:
    return {
        "DATABASE_MIGRATION_URL": TEST_DATABASE_MIGRATION_URL,
        "HMAC_SECRET_KEY": _settings().HMAC_SECRET_KEY.get_secret_value(),
    }


@requires_db
async def test_set_role_promove_a_reviewer_revoga_e_audita(owner_engine, clean_db):
    user_id = await _seed_plain_user(owner_engine, unique_email())
    assert await set_role(_role_config(), "REVIEWER", lambda _: "REVIEWER", user_id=user_id) == "changed"
    row = await _one(owner_engine, "SELECT role FROM users")
    session = await _one(owner_engine, "SELECT revoke_reason FROM auth_sessions")
    event = await _one(owner_engine, "SELECT action, user_id FROM audit_events")
    assert (row.role, session.revoke_reason) == ("REVIEWER", "role_changed")
    assert (event.action, event.user_id) == ("role_changed:USER->REVIEWER", user_id)


@requires_db
async def test_set_role_pelo_email(owner_engine, clean_db):
    email = unique_email()
    await _seed_plain_user(owner_engine, email)
    assert await set_role(_role_config(), "REVIEWER", lambda _: "REVIEWER", email=email.upper()) == "changed"
    assert (await _one(owner_engine, "SELECT role FROM users")).role == "REVIEWER"


@requires_db
async def test_set_role_recusa_admin_e_confirmacao_errada(owner_engine, clean_db):
    user_id = await _seed_plain_user(owner_engine, unique_email())
    with pytest.raises(ScriptError, match="não permitido"):
        await set_role(_role_config(), "ADMIN", lambda _: "ADMIN", user_id=user_id)
    with pytest.raises(ScriptError, match="confirmação"):
        await set_role(_role_config(), "REVIEWER", lambda _: "reviewer", user_id=user_id)
    row = await _one(owner_engine, "SELECT role FROM users")
    session = await _one(owner_engine, "SELECT revoked_at IS NULL AS active FROM auth_sessions")
    assert row.role == "USER" and session.active


@requires_db
async def test_set_role_nao_mexe_em_admin(owner_engine, clean_db):
    user_id = await _seed_plain_user(owner_engine, unique_email(), role="ADMIN")
    with pytest.raises(ScriptError, match="ADMIN"):
        await set_role(_role_config(), "USER", lambda _: "USER", user_id=user_id)
    assert (await _one(owner_engine, "SELECT role FROM users")).role == "ADMIN"


# --- hash_password --------------------------------------------------------------------------------


def _prompt(*answers: str):
    values = iter(answers)
    return lambda _label: next(values)


def test_hash_password_imprime_so_o_hash_e_nao_grava_arquivo(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    secret = "senha-do-admin-gerada-no-teste"
    assert hash_password_script.main([], prompt=_prompt(secret, secret)) == 0
    output = capsys.readouterr()
    printed = output.out.strip()
    assert printed.startswith("$argon2id$") and "\n" not in printed
    assert argon2.PasswordHasher().verify(printed, secret)
    assert secret not in output.out + output.err
    assert list(tmp_path.iterdir()) == []


def test_hash_password_nao_aceita_senha_por_argumento(capsys):
    with pytest.raises(SystemExit) as exc:
        hash_password_script.main(["minha-senha-no-argumento"], prompt=_prompt())
    assert exc.value.code == 2


def test_hash_password_recusa_senhas_diferentes_e_fracas(capsys):
    assert hash_password_script.main([], prompt=_prompt("senha-longa-numero-um", "senha-longa-numero-dois")) == 1
    assert hash_password_script.main([], prompt=_prompt("curta", "curta")) == 1
    assert hash_password_script.main([], prompt=_prompt("1qaz2wsx3edc", "1qaz2wsx3edc")) == 1
    assert "$argon2" not in capsys.readouterr().out
