"""Registra os modelos no Base.metadata. Importar antes do Alembic/autogenerate."""

import src.module.auth.model  # noqa: F401
import src.module.rooms.model  # noqa: F401
