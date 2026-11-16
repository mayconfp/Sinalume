"""Gera o hash Argon2id de uma senha, para o ADMIN_PASSWORD_HASH do .env.

Uso (no seu terminal):  uv run python -m scripts.hash_password

- A senha é pedida com getpass (sem eco), duas vezes. Nunca por argumento (iria para o histórico
  do shell e para a lista de processos) e nunca gravada em arquivo.
- Aplica a mesma política de senha da API (12 a 128 caracteres, fora da lista de senhas comuns).
- Imprime SÓ o hash. No .env, coloque-o entre aspas simples (por causa dos `$`):
  ADMIN_PASSWORD_HASH='$argon2id$...'
"""

import argparse
import getpass
import sys

from src.util.passwords import hash_password, password_policy_problem


def main(argv: list[str] | None = None, prompt=getpass.getpass) -> int:
    parser = argparse.ArgumentParser(
        prog="hash_password",
        description="Gera o hash Argon2id. A senha é pedida no terminal; não aceita argumentos.",
    )
    parser.parse_args(argv)  # qualquer argumento (ex.: a senha) é recusado com código 2

    password = prompt("Senha: ")
    if password != prompt("Repita a senha: "):
        print("As senhas não conferem.", file=sys.stderr)
        return 1
    problem = password_policy_problem(password)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    print(hash_password(password))
    return 0


if __name__ == "__main__":
    sys.exit(main())
