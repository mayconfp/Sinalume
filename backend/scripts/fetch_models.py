"""Baixa e confere os modelos e os bundles do avatar em backend/models/ (ver docs/architecture.md).

Roda uma vez, antes de subir a API:
    cd backend && uv run python -m scripts.fetch_models [--neural | --no-neural] [--seed-from DIR]

O que já estiver íntegro no destino é pulado. O que faltar é copiado de --seed-from (só se o
SHA-256 bater) ou baixado para uma pasta de staging, conferido e só então movido para o destino.
Nada baixado é executado. Sai com código 0 só se tudo estiver íntegro.
"""

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from src.core.config import BACKEND_DIR, PROJECT_ROOT
from src.ml import registry, safe_load

MODELS_DIR = BACKEND_DIR / "models"
LOG_FILE = MODELS_DIR / "fetch_models.log"
GB = 1_000_000_000

WHISPER_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
WHISPER_REVISION = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"

NEURAL_REPO = "https://gitlab.lavid.ufpb.br/vlibras-deeplearning/translator-models.git"
NEURAL_TAG = "v1.3.4"
NEURAL_COMMIT = "2c6cfa5965e4d049400c24b377ab2e18b8472790"

BUNDLES_REPO = "https://gitlab.lavid.ufpb.br/vlibras-public/vlibras-dictionary/vlibras-dictionary-sources.git"
BUNDLES_COMMIT = "f8ddb378affd0d6da42f04c9fc888dafe1cc1299"
BUNDLES_PATH = "FILES/BUNDLES/2018.3.1/WEBGL/BR"
BUNDLES_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-bundles-2018.3.1-BR.sha256"
BUNDLES_DEST = MODELS_DIR / "vlibras-bundles-2018.3.1" / "BR"

# Build Unity do player (LGPL-3.0), servido pelo player_server. Ver docs/architecture.md.
PLAYER_REPO = "spbgovbr-vlibras/vlibras-player-webjs"
PLAYER_COMMIT = "5389767f8dcb915e6cd1a768095bfefa825c3d14"
PLAYER_MANIFEST = safe_load.CHECKSUMS_DIR / "vlibras-player-webjs-5389767.sha256"
PLAYER_DEST = MODELS_DIR / "vlibras-player-webjs-5389767"
# Os mesmos .task do treino (training/checksums/mediapipe.sha256), servidos ao navegador (docs/machine-learning.md).
MEDIAPIPE_DEST = MODELS_DIR / "mediapipe"
MEDIAPIPE_URLS = {
    "hand_landmarker.task": "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
    "pose_landmarker_lite.task": "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
    "face_landmarker.task": "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
}

# Voz do Piper (docs/architecture.md): faber, pt-BR, qualidade média. Dados CC0, modelo
# treinado a partir do Hi-Fi TTS (CC BY 4.0), repositório de vozes MIT. Revisão fixada no Hugging Face.
PIPER_REPO = "rhasspy/piper-voices"
PIPER_REVISION = "0e65c26a78e9a841beb05f417d0240aca74d38cb"
PIPER_PATH = "pt/pt_BR/faber/medium"
PIPER_DEST = MODELS_DIR / "piper-pt_BR-faber-medium"

_POINTER = re.compile(r"oid sha256:([0-9a-f]{64})\s+size (\d+)")
_FORBIDDEN = set('<>:"|?*\\') | {chr(c) for c in range(32)}

logger = logging.getLogger("fetch_models")

# fetcher(nomes, staging) -> {nome: motivo da falha}. Grava os arquivos em staging/<nome>.
Fetcher = Callable[[list[str], Path], dict[str, str]]


class FetchError(RuntimeError):
    pass


@dataclass
class Report:
    label: str
    expected: int = 0
    skipped: int = 0
    seeded: int = 0
    downloaded: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)
    note: str = ""

    @property
    def ok(self) -> bool:
        return not self.failures and self.skipped + self.seeded + self.downloaded == self.expected


def safe_relpath(name: str) -> bool:
    """Nome relativo seguro: segmentos sem '..', sem caracteres proibidos no Windows."""
    if not name or name.startswith("/") or any(c in _FORBIDDEN for c in name):
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def file_matches(path: Path, digest: str) -> bool:
    return path.is_file() and safe_load.sha256_file(path) == digest


def sync_files(
    label: str,
    dest: Path,
    expected: dict[str, str],
    fetch: Fetcher,
    seed_dir: Path | None = None,
    max_bytes: int | None = None,
) -> Report:
    """Deixa `dest` com exatamente os arquivos de `expected` (nome -> SHA-256) íntegros."""
    report = Report(label=label, expected=len(expected))
    bad = [name for name in expected if not safe_relpath(name)]
    if bad:
        report.failures = [(name, "nome inválido") for name in bad]
        return report

    missing = []
    for name, digest in expected.items():
        if file_matches(dest / name, digest):
            report.skipped += 1
        else:
            missing.append(name)
    if not missing:
        return report

    staging = dest.parent / f".{dest.name}.staging"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        to_fetch = []
        for name in missing:
            source = seed_dir / name if seed_dir else None
            if source is not None and file_matches(source, expected[name]):
                (staging / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, staging / name)
                _install(staging, dest, name)
                report.seeded += 1
            else:
                to_fetch.append(name)

        if to_fetch:
            fetch_failures = fetch(to_fetch, staging)
            total = sum((staging / n).stat().st_size for n in to_fetch if (staging / n).is_file())
            if max_bytes is not None and total > max_bytes:
                report.failures = [("*", f"passou do teto de {max_bytes / GB:.1f} GB ({total / GB:.3f} GB)")]
                return report
            for name in to_fetch:
                if name in fetch_failures:
                    report.failures.append((name, fetch_failures[name]))
                elif not (staging / name).is_file():
                    report.failures.append((name, "não baixado"))
                elif safe_load.sha256_file(staging / name) != expected[name]:
                    report.failures.append((name, "SHA-256 diferente"))
                else:
                    _install(staging, dest, name)
                    report.downloaded += 1
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return report


def _install(staging: Path, dest: Path, name: str) -> None:
    target = dest / name
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staging / name, target)


# --- fetchers ------------------------------------------------------------------


class _TempDir:
    """Pasta temporária em backend/models/ que também apaga arquivos somente leitura do git (Windows)."""

    def __enter__(self) -> str:
        self.path = tempfile.mkdtemp(prefix=".tmp-", dir=MODELS_DIR)
        return self.path

    def __exit__(self, *_exc: object) -> None:
        def make_writable(func, path, _info):  # noqa: ANN001
            os.chmod(path, 0o600)
            func(path)

        shutil.rmtree(self.path, onexc=make_writable)


def _git(*args: str, cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
    result = subprocess.run(  # noqa: S603 - argumentos fixos, sem shell
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        raise FetchError(f"git {args[0]} falhou (código {result.returncode})")
    return result.stdout.strip()


def require_git() -> None:
    for command in (["git", "--version"], ["git", "lfs", "version"]):
        if shutil.which(command[0]) is None or subprocess.run(command, capture_output=True, check=False).returncode:  # noqa: S603
            raise FetchError(f"'{' '.join(command[:-1])}' não encontrado: instale git e git-lfs")


def whisper_fetcher(names: list[str], staging: Path) -> dict[str, str]:
    from huggingface_hub import hf_hub_download

    failures = {}
    for name in names:
        try:
            hf_hub_download(WHISPER_REPO, name, revision=WHISPER_REVISION, local_dir=staging)
        except Exception as exc:  # noqa: BLE001
            failures[name] = f"download falhou ({type(exc).__name__})"
    return failures


def piper_fetcher(names: list[str], staging: Path) -> dict[str, str]:
    """A voz do Piper na revisão fixada. O SHA-256 é conferido por sync_files."""
    from huggingface_hub import hf_hub_download

    failures = {}
    for name in names:
        try:
            downloaded = hf_hub_download(PIPER_REPO, f"{PIPER_PATH}/{name}", revision=PIPER_REVISION, local_dir=staging)
            os.replace(downloaded, staging / name)
        except Exception as exc:  # noqa: BLE001
            failures[name] = f"download falhou ({type(exc).__name__})"
    return failures


def neural_fetcher(names: list[str], staging: Path) -> dict[str, str]:
    with _TempDir() as tmp:
        clone = Path(tmp) / "repo"
        _git("clone", "-q", "--depth", "1", "--branch", NEURAL_TAG, NEURAL_REPO, str(clone))
        if _git("rev-parse", "HEAD", cwd=clone) != NEURAL_COMMIT:
            return {name: f"o commit da tag {NEURAL_TAG} mudou" for name in names}
        _git("lfs", "pull", "--include", ",".join(names), cwd=clone)
        for name in names:
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clone / name, staging / name)
    return {}


def player_fetcher(names: list[str], staging: Path) -> dict[str, str]:
    """Arquivos de src/target/ no commit fixado (raw do GitHub). O SHA-256 é conferido por sync_files."""
    import httpx

    failures = {}
    with httpx.Client(timeout=120, follow_redirects=False) as client:
        for name in names:
            url = f"https://raw.githubusercontent.com/{PLAYER_REPO}/{PLAYER_COMMIT}/src/target/{name}"
            try:
                response = client.get(url)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                failures[name] = f"download falhou ({type(exc).__name__})"
                continue
            (staging / name).write_bytes(response.content)
    return failures


def mediapipe_fetcher(names: list[str], staging: Path) -> dict[str, str]:
    """Os .task do MediaPipe (Apache-2.0) das URLs fixas, versão 1. O SHA-256 é conferido por sync_files."""
    import httpx

    failures = {}
    with httpx.Client(timeout=120, follow_redirects=False) as client:
        for name in names:
            url = MEDIAPIPE_URLS.get(name)
            if url is None:
                failures[name] = "sem URL fixada"
                continue
            try:
                response = client.get(url)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                failures[name] = f"download falhou ({type(exc).__name__})"
                continue
            (staging / name).write_bytes(response.content)
    return failures


def bundle_pointers() -> dict[str, tuple[str, int]]:
    """Ponteiros LFS de WEBGL/BR no commit fixado: nome -> (sha256, tamanho)."""
    with _TempDir() as tmp:
        clone = Path(tmp) / "repo"
        _git("clone", "-q", "--filter=blob:none", "--no-checkout", BUNDLES_REPO, str(clone))
        _git("sparse-checkout", "set", "--no-cone", f"{BUNDLES_PATH}/*", cwd=clone)
        _git("checkout", "-q", BUNDLES_COMMIT, cwd=clone)
        if _git("rev-parse", "HEAD", cwd=clone) != BUNDLES_COMMIT:
            raise FetchError("commit dos bundles diferente do fixado")
        pointers = {}
        for path in (clone / BUNDLES_PATH).iterdir():
            match = _POINTER.search(path.read_text(encoding="utf-8"))
            if match:
                pointers[path.name] = (match.group(1), int(match.group(2)))
        return pointers


def make_bundle_fetcher(expected: dict[str, str], max_bytes: int, concurrency: int = 8) -> Fetcher:
    def fetch(names: list[str], staging: Path) -> dict[str, str]:
        pointers = bundle_pointers()
        failures = {}
        wanted = []
        for name in names:
            if name not in pointers:
                failures[name] = "ausente nos ponteiros do commit fixado"
            elif pointers[name][0] != expected[name]:
                failures[name] = "ponteiro difere do manifesto versionado"
            else:
                wanted.append(name)
        if sum(pointers[n][1] for n in wanted) > max_bytes:
            raise FetchError(f"bundles passariam do teto de {max_bytes / GB:.1f} GB")
        failures.update(asyncio.run(_download_lfs(wanted, pointers, staging, concurrency)))
        return failures

    return fetch


async def _download_lfs(
    names: list[str], pointers: dict[str, tuple[str, int]], staging: Path, concurrency: int
) -> dict[str, str]:
    import httpx

    headers = {"Accept": "application/vnd.git-lfs+json", "Content-Type": "application/vnd.git-lfs+json"}
    failures: dict[str, str] = {}
    semaphore = asyncio.Semaphore(concurrency)
    done = 0

    async def one(client: httpx.AsyncClient, name: str, action: dict) -> None:
        nonlocal done
        async with semaphore:
            for attempt in range(4):
                try:
                    response = await client.get(action["href"], headers=action.get("header", {}))
                    response.raise_for_status()
                    (staging / name).write_bytes(response.content)
                    break
                except httpx.HTTPError as exc:
                    if attempt == 3:
                        failures[name] = f"download falhou após 4 tentativas ({type(exc).__name__})"
                        return
                    await asyncio.sleep(2 * (attempt + 1))
            done += 1
            if done % 2000 == 0:
                logger.info("  bundles: %d/%d baixados", done, len(names))

    async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=20), follow_redirects=True) as client:
        for start in range(0, len(names), 100):
            chunk = names[start : start + 100]
            body = {
                "operation": "download",
                "transfers": ["basic"],
                "objects": [{"oid": pointers[n][0], "size": pointers[n][1]} for n in chunk],
            }
            response = await client.post(f"{BUNDLES_REPO}/info/lfs/objects/batch", headers=headers, content=json.dumps(body))
            response.raise_for_status()
            by_oid = {obj["oid"]: obj for obj in response.json()["objects"]}
            tasks = []
            for name in chunk:
                obj = by_oid.get(pointers[name][0], {})
                if "actions" not in obj:
                    failures[name] = "o servidor LFS não devolveu o link"
                else:
                    tasks.append(one(client, name, obj["actions"]["download"]))
            await asyncio.gather(*tasks)
    return failures


# --- NFD -------------------------------------------------------------------------


def nfd_report(names: list[str], out_file: Path) -> tuple[list[str], list[str]]:
    """Nomes fora de NFC e colisões (dois nomes com o mesmo NFC). Grava a lista em out_file."""
    not_nfc = sorted(n for n in names if not unicodedata.is_normalized("NFC", n))
    by_nfc: dict[str, list[str]] = {}
    for name in names:
        by_nfc.setdefault(unicodedata.normalize("NFC", name), []).append(name)
    collisions = sorted(key for key, group in by_nfc.items() if len(group) > 1)
    lines = [f"{name}\t{unicodedata.normalize('NFC', name)}" for name in not_nfc]
    out_file.write_text(
        "# Nomes de bundle fora de NFC (original<TAB>NFC). Gerado por scripts/fetch_models.py\n"
        + "".join(line + "\n" for line in lines),
        encoding="utf-8",
        newline="\n",
    )
    return not_nfc, collisions


# --- artefatos ---------------------------------------------------------------------


def run_whisper(seed_root: Path | None) -> Report:
    dest = MODELS_DIR / "whisper-large-v3-turbo"
    expected = safe_load.read_manifest(registry.WHISPER_MANIFEST)
    return sync_files("Whisper large-v3-turbo", dest, expected, whisper_fetcher, _seed(seed_root, dest), int(1.7 * GB))


def run_tagger() -> Report:
    report = Report(label="vlibras-translator (tagger.pkl)", expected=1)
    try:
        safe_load.verify_checksums(registry._vlibras_package_dir(), registry.VLIBRAS_PACKAGE_MANIFEST)
        report.skipped = 1
        report.note = "pacote instalado, nada a baixar"
    except (safe_load.ChecksumError, registry.ModelLoadError) as exc:
        report.failures.append(("data/tagger.pkl", f"{exc}; rode `uv sync --all-extras`"))
    return report


def run_neural(seed_root: Path | None) -> Report:
    dest = MODELS_DIR / "vlibras-v1.3.4"
    expected = safe_load.read_manifest(registry.VLIBRAS_MANIFEST)
    return sync_files("VLibras neural v1.3.4", dest, expected, neural_fetcher, _seed(seed_root, dest), int(0.2 * GB))


def run_bundles(seed_root: Path | None) -> Report:
    expected = safe_load.read_manifest(BUNDLES_MANIFEST)
    fetch = make_bundle_fetcher(expected, int(0.8 * GB))
    report = sync_files("Bundles WEBGL/BR", BUNDLES_DEST, expected, fetch, _seed(seed_root, BUNDLES_DEST), int(0.8 * GB))
    (BUNDLES_DEST.parent / "SOURCE.txt").write_text(
        f"Fonte: {BUNDLES_REPO}\nCommit: {BUNDLES_COMMIT}\nCaminho: {BUNDLES_PATH}\n"
        "Licença: GPL-3.0. Sinais do VLibras, LAViD/UFPB.\n"
        f"Manifesto: backend/src/ml/checksums/{BUNDLES_MANIFEST.name}\n",
        encoding="utf-8",
        newline="\n",
    )
    not_nfc, collisions = nfd_report(list(expected), BUNDLES_DEST.parent / "BR.nfd.txt")
    logger.info("NFD: %d nomes de bundle fora de NFC (lista em BR.nfd.txt); %d colisões NFC", len(not_nfc), len(collisions))
    for name in not_nfc[:20]:
        logger.info("  NFD: %s -> NFC: %s", ascii(name), unicodedata.normalize("NFC", name))
    for key in collisions:
        logger.warning("  colisão NFC: %r", key)
    report.note = f"{len(not_nfc)} nomes NFD, {len(collisions)} colisões"
    return report


def run_player(seed_root: Path | None) -> Report:
    expected = safe_load.read_manifest(PLAYER_MANIFEST)
    report = sync_files("Player VLibras (build Unity)", PLAYER_DEST, expected, player_fetcher, _seed(seed_root, PLAYER_DEST), 30_000_000)
    (PLAYER_DEST.parent / f"{PLAYER_DEST.name}.SOURCE.txt").write_text(
        f"Fonte: https://github.com/{PLAYER_REPO}\nCommit: {PLAYER_COMMIT}\nCaminho: src/target\n"
        "Licença: LGPL-3.0. VLibras Player, LAViD/UFPB.\n"
        f"Manifesto: backend/src/ml/checksums/{PLAYER_MANIFEST.name}\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def run_mediapipe(seed_root: Path | None) -> Report:
    from src.web.frontend import MEDIAPIPE_MANIFEST

    expected = safe_load.read_manifest(MEDIAPIPE_MANIFEST)
    return sync_files("MediaPipe (.task)", MEDIAPIPE_DEST, expected, mediapipe_fetcher,
                      _seed(seed_root, MEDIAPIPE_DEST), 30_000_000)


def run_piper(seed_root: Path | None) -> Report:
    expected = safe_load.read_manifest(registry.PIPER_MANIFEST)
    report = sync_files("Voz Piper pt_BR-faber-medium", PIPER_DEST, expected, piper_fetcher,
                        _seed(seed_root, PIPER_DEST), 100_000_000)
    (PIPER_DEST.parent / f"{PIPER_DEST.name}.SOURCE.txt").write_text(
        f"Fonte: https://huggingface.co/{PIPER_REPO}\nRevisão: {PIPER_REVISION}\nCaminho: {PIPER_PATH}\n"
        "Licença: voz faber com dados CC0, treinada a partir do Hi-Fi TTS (CC BY 4.0); repositório MIT.\n"
        f"Manifesto: backend/src/ml/checksums/{registry.PIPER_MANIFEST.name}\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def _seed(seed_root: Path | None, dest: Path) -> Path | None:
    if seed_root is None:
        return None
    candidate = seed_root / dest.relative_to(MODELS_DIR)
    return candidate if candidate.is_dir() else None


def neural_default() -> bool:
    value = os.environ.get("VLIBRAS_NEURAL_ENABLED")
    env_file = PROJECT_ROOT / ".env"
    if value is None and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("VLIBRAS_NEURAL_ENABLED="):
                value = line.split("=", 1)[1].strip()
    return (value or "false").lower() in ("1", "true", "yes")


def _guard(label: str, step: Callable[[], Report]) -> Report:
    try:
        return step()
    except (FetchError, OSError, ValueError, safe_load.ChecksumError) as exc:
        return Report(label=label, failures=[("*", f"{type(exc).__name__}: {exc}")])


def print_summary(reports: list[Report]) -> None:
    logger.info("=" * 72)
    logger.info("%-34s %8s %8s %8s %8s %6s", "Artefato", "esperado", "pulados", "copiados", "baixados", "falhas")
    for r in reports:
        logger.info("%-34s %8d %8d %8d %8d %6d", r.label, r.expected, r.skipped, r.seeded, r.downloaded, len(r.failures))
        if r.note:
            logger.info("  obs.: %s", r.note)
        for name, reason in r.failures[:50]:
            logger.error("  FALHA %s: %s", name, reason)
        if len(r.failures) > 50:
            logger.error("  ... e mais %d falhas", len(r.failures) - 50)
    logger.info("=" * 72)
    logger.info("RESULTADO: %s", "tudo íntegro" if all(r.ok for r in reports) else "HÁ FALHAS")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--neural", action=argparse.BooleanOptionalAction, default=None,
                        help="baixa o modelo neural (padrão: VLIBRAS_NEURAL_ENABLED)")
    parser.add_argument("--seed-from", type=Path, default=None,
                        help="pasta local de onde copiar arquivos que batam com o checksum")
    parser.add_argument("--only", choices=["whisper", "tagger", "neural", "bundles", "player", "mediapipe", "piper"], action="append",
                        help="baixa só os itens indicados (ex.: --only player no CI, sem os 0,7 GB de modelos)")
    args = parser.parse_args(argv)

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    # Console do Windows (cp1252) não imprime acentos decompostos: força UTF-8.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(LOG_FILE, encoding="utf-8")],
        force=True,
    )
    # URLs de download (algumas com tokens assinados) não vão para o log.
    for noisy in ("httpx", "httpcore", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    neural = neural_default() if args.neural is None else args.neural
    seed_root = args.seed_from.resolve() if args.seed_from else None
    logger.info("Destino: %s | neural: %s | seed: %s", MODELS_DIR, neural, seed_root or "-")

    reports = []
    try:
        require_git()
    except FetchError as exc:
        logger.warning("%s (só necessário se faltar o modelo neural ou bundles)", exc)

    only = set(args.only or [])

    def wanted(item: str) -> bool:
        return not only or item in only

    if wanted("whisper"):
        reports.append(_guard("Whisper large-v3-turbo", lambda: run_whisper(seed_root)))
    if wanted("tagger"):
        reports.append(_guard("vlibras-translator (tagger.pkl)", run_tagger))
    if (neural and not only) or "neural" in only:
        reports.append(_guard("VLibras neural v1.3.4", lambda: run_neural(seed_root)))
    elif not only:
        logger.info("Modelo neural: não solicitado (VLIBRAS_NEURAL_ENABLED=false)")
    if wanted("bundles"):
        reports.append(_guard("Bundles WEBGL/BR", lambda: run_bundles(seed_root)))
    if wanted("player"):
        reports.append(_guard("Player VLibras (build Unity)", lambda: run_player(seed_root)))
    if wanted("mediapipe"):
        reports.append(_guard("MediaPipe (.task)", lambda: run_mediapipe(seed_root)))
    if wanted("piper"):
        reports.append(_guard("Voz Piper pt_BR-faber-medium", lambda: run_piper(seed_root)))

    print_summary(reports)
    return 0 if all(r.ok for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
