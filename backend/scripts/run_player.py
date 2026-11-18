"""Sobe o servidor do player do avatar, numa origem separada do app.

Uso:  uv run python -m scripts.run_player [--port 8001]

Em 127.0.0.1 (o app fica em localhost): host diferente, então o player não recebe os cookies do app.
Sem header `server` e sem confiar em X-Forwarded-For (o player não usa o IP para nada).
"""

import argparse
from typing import Any

HOST = "127.0.0.1"


def uvicorn_options(port: int) -> dict[str, Any]:
    return {
        "host": HOST,
        "port": port,
        "factory": True,
        "server_header": False,
        "proxy_headers": False,
    }


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    uvicorn.run("src.player_server.app:create_player_app", **uvicorn_options(args.port))


if __name__ == "__main__":
    main()
