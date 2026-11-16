"""O uv ignora o teto do requires-python das dependências (ver docs/adr/005-python-3-12.md).

Estes testes garantem, com os metadados do pacote instalado, que o Python em uso e o
requires-python do projeto respeitam o que o vlibras-translator declara.
"""

import sys
import tomllib
from importlib.metadata import metadata
from pathlib import Path

from packaging.specifiers import SpecifierSet
from packaging.version import Version

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _vlibras_requires_python() -> SpecifierSet:
    declared = metadata("vlibras-translator").get("Requires-Python")
    assert declared, "vlibras-translator sem Requires-Python nos metadados"
    return SpecifierSet(declared)


def _project_requires_python() -> SpecifierSet:
    return SpecifierSet(tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["requires-python"])


def test_python_em_uso_respeita_o_vlibras_translator():
    running = Version(".".join(str(part) for part in sys.version_info[:3]))
    allowed = _vlibras_requires_python()
    assert running in allowed, f"Python {running} fora do Requires-Python do vlibras-translator ({allowed})"


def test_requires_python_do_projeto_nao_e_mais_largo_que_o_do_vlibras():
    project, package = _project_requires_python(), _vlibras_requires_python()
    # Toda versão aceita pelo projeto precisa ser aceita pelo pacote. Amostra de 3.8 a 3.20,
    # com patches 0 e 99, cobre os limites de minor das duas especificações.
    candidates = [Version(f"3.{minor}.{patch}") for minor in range(8, 21) for patch in (0, 99)]
    wider = [str(v) for v in candidates if v in project and v not in package]
    assert not wider, f"requires-python do projeto ({project}) aceita versões que o pacote recusa: {wider}"
