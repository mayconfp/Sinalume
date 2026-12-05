"""Sobe a API com as opções de segurança do uvicorn explícitas (ver docs/architecture.md).

Uso:  uv run python -m scripts.run_api [--port 8000]

- Sem o header `server: uvicorn`.
- `X-Forwarded-For` só é aceito de proxies listados em FORWARDED_ALLOW_IPS. Vazio (o padrão): sem
  proxy, o header é ignorado e ninguém forja o IP usado pelo rate limit e pelo bloqueio de força bruta.
  No desenvolvimento com o proxy do Vite: FORWARDED_ALLOW_IPS=127.0.0.1.
- Só em 127.0.0.1: em produção, o acesso de fora passa pelo proxy TLS.
- Mensagem de WebSocket com teto: o maior quadro do /signs/ao-vivo (docs/balanceamento.md). Acima disso, o
  uvicorn fecha a conexão antes de a mensagem chegar ao app.
"""

import argparse
from typing import Any

from src.core.config import Settings, get_settings
from src.module.signs.ao_vivo import MAX_BYTES_QUADRO

HOST = "127.0.0.1"


def uvicorn_options(settings: Settings, port: int) -> dict[str, Any]:
    trusted = settings.FORWARDED_ALLOW_IPS
    return {
        "host": HOST,
        "port": port,
        "server_header": False,
        "date_header": True,
        "proxy_headers": bool(trusted),
        # Sem proxies confiáveis, uma lista vazia de fato (o padrão do uvicorn confiaria em 127.0.0.1).
        "forwarded_allow_ips": ",".join(trusted) if trusted else "",
        "ws_max_size": MAX_BYTES_QUADRO,
    }


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run("src.main:app", **uvicorn_options(get_settings(), args.port))


if __name__ == "__main__":
    main()
