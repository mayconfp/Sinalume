"""Pontos da mão para o alfabeto manual (datilologia) da Libras, tirados das fontes com licença livre.

Só a mão: os 21 pontos (x, y, z) do HandLandmarker do MediaPipe e o lado. Nada do rosto nem do corpo,
e nenhuma imagem é guardada.

As fontes ficam em SINALUME_DATA_DIR/alfabeto/<pasta>/ e são conferidas pelo tamanho e pelo SHA-256 de
training/checksums/alfabeto.sha256 antes de qualquer leitura. Os zips são lidos na memória, sem extrair
nada para o disco, com estas checagens:
- os nomes dos arquivos são conferidos (anti path traversal);
- há teto para o número de arquivos e para o tamanho de cada um (anti zip bomb);
- cada imagem é conferida pelos bytes mágicos (só JPEG e PNG) e pelas dimensões declaradas no
  cabeçalho, antes de decodificar (anti bomba de descompressão);
- os rótulos vêm de uma lista fechada de letras.

Saída em SINALUME_DATA_DIR/landmarks-alfabeto/:
- <fonte>.npz com as amostras paradas (uma mão por amostra): `pontos` (N, 21, 3) float32, `letra`,
  `lado` ("E", "D" ou "?", o rótulo do MediaPipe como veio, sem espelhar), `particao` (a divisão da
  própria fonte, se houver), `origem` (o arquivo dentro do zip) e `proporcao` (largura/altura da imagem
  medida, NaN nas fontes de pontos prontos);
- <fonte>-sequencias.npz com as sequências das letras com movimento (só o VisuAll, por enquanto);
- manifesto.json com a fonte, a licença, o SHA-256 da entrada e da saída e a taxa de detecção por letra.

Extrair uma fonte não decide se ela entra no treino: isso fica no plano do alfabeto.

Uso: python -m treino.alfabeto [elainesilva|gabrielbraga|larissa|gabiru420|visuall|benchmarking|librasign|tudo]
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import struct
import sys
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import numpy as np

from treino.config import CHECKSUMS, data_dir
from treino.fontes import Entry, read_list, safe_relative
from treino.manifesto import sha256

VERSAO = 1
LETRAS = tuple("ABCÇDEFGHIJKLMNOPQRSTUVWXYZ")
LETRAS_COM_MOVIMENTO = frozenset("ÇHJKXZ")
"""O Y fica de fora até a decisão do plano (há fontes que o descrevem com movimento)."""
APELIDOS = {"D1": "D", "D2": "D"}
"""Rótulos de uma fonte que são a mesma letra (o Roboflow da ElaineSilva separa o D em dois ângulos)."""
PARTICOES = ("train", "valid", "test")
N_MAO = 21

MAX_ARQUIVOS = 50_000
MAX_BYTES_IMAGEM = 20 * 1024 * 1024
MAX_BYTES_JSON = 50 * 1024 * 1024
MAX_BYTES_CSV = 64 * 1024 * 1024
MAX_BYTES_NPZ = 5 * 1024 * 1024
MAX_LINHAS_CSV = 200_000
MAX_LADO = 8192
MAX_PIXELS = 40_000_000
MAX_QUADROS = 600
MAX_COORD = 10.0
"""Teto do valor absoluto de uma coordenada vinda pronta (CSV e npz): acima disso a amostra é inválida."""

PNG_MAGICO = b"\x89PNG\r\n\x1a\n"
JPEG_MAGICO = b"\xff\xd8\xff"
JPEG_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


class EntradaInvalida(ValueError):
    pass


@dataclass(frozen=True)
class FonteAlfabeto:
    nome: str
    licenca: str
    """Identificador SPDX da licença conferida na página oficial."""
    registro: str
    arquivo: str
    """Caminho relativo a SINALUME_DATA_DIR/alfabeto, igual ao da lista de checksums."""
    formato: str
    """"coco" (export do Roboflow), "pastas" (uma pasta por letra), "csv" (pontos prontos) ou "visuall"."""
    observacao: str
    pasta: str = ""
    """Se dada, só os arquivos dentro de uma pasta com esse nome (ex.: as fotos originais, sem as aumentadas)."""
    so_local: bool = False
    """Licença que permite treinar aqui, mas não publicar os pesos sem análise (ex.: GPL, copyleft)."""
    um_por_original: bool = False
    """Export do Roboflow com aumento: fica só a primeira cópia de cada foto original (nome antes de `.rf.`)."""


FONTES_ALFABETO = {
    "elainesilva": FonteAlfabeto(
        "Alfabeto em libras (Roboflow Universe, ElaineSilva), versão 6",
        "CC-BY-4.0",
        "https://universe.roboflow.com/elainesilva/alfabeto-em-libras-qrvnw",
        "roboflow-elainesilva/dataset.zip",
        "coco",
        "Fotos de várias pessoas, esticadas para 640×640 pelo Roboflow (a proporção original se perdeu).",
    ),
    "gabrielbraga": FonteAlfabeto(
        "LIBRAS - Brazilian Sign Language (Kaggle, gabrielbraga2536)",
        "ODbL-1.0",
        "https://www.kaggle.com/datasets/gabrielbraga2536/libras-brazilian-sign-language",
        "gabrielbraga2536/dataset.zip",
        "pastas",
        "Uma pessoa, recortes da webcam a cada 0,5 s. ODbL: o modelo é obra produzida e leva o aviso.",
    ),
    "larissa": FonteAlfabeto(
        "Libras (Kaggle, larissadesouzacosta)",
        "Apache-2.0",
        "https://www.kaggle.com/datasets/larissadesouzacosta/libras",
        "larissadesouzacosta/dataset.zip",
        "pastas",
        "Imagens 64×64 de origem não documentada; entrada no treino pendente de decisão.",
    ),
    "gabiru420": FonteAlfabeto(
        "Brazilian Sign Language Alphabet Landmarks (Kaggle, gabiru420)",
        "MIT",
        "https://www.kaggle.com/datasets/gabiru420/brazilian-sign-language-alphabet-landmarks",
        "gabiru420/dataset.zip",
        "csv",
        "Pontos já extraídos, relativos ao pulso e com escala ±1 (sem as coordenadas da imagem).",
    ),
    "visuall": FonteAlfabeto(
        "VisuAll2K26 (GitHub), pontos de treino",
        "MIT",
        "https://github.com/VisuAll2K26/VisuAll2K26.github.io/tree/dece557d58a36c8db499c7bf390b08806b6f98d5",
        "visuall/repo.zip",
        "visuall",
        "Uma pessoa; sequências de H, J, K, X e Z e fotos de algumas letras paradas; só x e y (z = NaN).",
    ),
    "benchmarking": FonteAlfabeto(
        "benchmarking-libras (GitHub), alfabeto_libras_dataset",
        "MIT",
        "https://github.com/lucavillela/benchmarking-libras/tree/b130ba870b86324cd3c41e6ad3c9039ccb066171",
        "benchmarking-libras/repo.zip",
        "pastas",
        "Fotos de celular, só as originais (a pasta 'aumentado' deriva delas). As HEIC ficam de fora (sem "
        "leitor aprovado) e a pasta 'h e k' mistura duas letras.",
        pasta="alfabeto_libras_dataset",
    ),
    "librasign": FonteAlfabeto(
        "Libras Landmark Dataset A-Z (Kaggle, heitorccf), do projeto LibraSign",
        "GPL-3.0",
        "https://www.kaggle.com/datasets/heitorccf/librasign",
        "librasign/dataset.zip",
        "csv_por_letra",
        "Pontos do MediaPipe, 1000 quadros seguidos por letra (uma sessão); H, J, K, X e Z só com a forma da "
        "mão, sem o movimento. GPL-3.0: só treino local; pesos com ela não são publicados sem análise.",
        so_local=True,
    ),
    "rf_libras_unificado": FonteAlfabeto(
        "libras-unificado (Roboflow Universe, MELs Workspace), versão 1",
        "CC-BY-4.0",
        "https://universe.roboflow.com/mel-cabral-fiore-brito/libras-unificado/dataset/1",
        "roboflow-libras-unificado/dataset.zip",
        "coco",
        "Quadros de vídeos de webcam, esticados para 640×640, com 3 cópias aumentadas de cada (só a primeira "
        "entra). Pode repetir fotos de outros projetos do Roboflow.",
        um_por_original=True,
    ),
    "rf_daniel": FonteAlfabeto(
        "Alfabeto (Roboflow Universe, Daniel), versão 2",
        "CC0-1.0",
        "https://universe.roboflow.com/daniel-8hh9e/alfabeto-gm5a7/dataset/2",
        "roboflow-daniel/dataset.zip",
        "coco",
        "Fotos 640×640 esticadas; 15 por letra, com H, K e X só na forma da mão.",
        um_por_original=True,
    ),
    "rf_libras_vgdbu": FonteAlfabeto(
        "libras-project (Roboflow Universe, Libras), versão 5",
        "CC-BY-4.0",
        "https://universe.roboflow.com/libras-vgdbu/libras-project-nkd5g/dataset/5",
        "roboflow-libras-vgdbu/dataset.zip",
        "coco",
        "Fotos pequenas com cópias aumentadas (só a primeira entra); letras paradas e Y.",
        um_por_original=True,
    ),
    "rf_libra_project": FonteAlfabeto(
        "Libras project (Roboflow Universe, libra project), versão 1",
        "CC-BY-4.0",
        "https://universe.roboflow.com/libra-project/libras-project/dataset/1",
        "roboflow-libra-project/dataset.zip",
        "coco",
        "A versão publicada tem só A e B (79 fotos).",
        um_por_original=True,
    ),
}


# ---------------------------------------------------------------------------------------------------
# Conferência da entrada


def entradas_checksum(path: Path = CHECKSUMS / "alfabeto.sha256") -> dict[str, Entry]:
    return {e.name: e for e in read_list(path)}


def conferir(arquivo: Path, esperado: Entry) -> str:
    """Confere o tamanho e o SHA-256 antes de abrir o arquivo. Devolve o SHA-256."""
    tamanho = arquivo.stat().st_size
    if tamanho != esperado.size:
        raise EntradaInvalida(f"{arquivo.name}: tamanho {tamanho}, esperado {esperado.size}")
    digest = sha256(arquivo)
    if digest != esperado.digest:
        raise EntradaInvalida(f"{arquivo.name}: SHA-256 não confere")
    return digest


def rotulo(nome: str) -> str | None:
    letra = APELIDOS.get(nome.strip().upper(), nome.strip().upper())
    return letra if letra in LETRAS else None


def membros(z: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """Arquivos do zip, sem pastas nem arquivos ocultos. Recusa o zip inteiro se algum nome for inseguro."""
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > MAX_ARQUIVOS:
        raise EntradaInvalida(f"zip com {len(infos)} arquivos (teto {MAX_ARQUIVOS})")
    out = {}
    for info in infos:
        try:
            partes = safe_relative(info.filename).parts
        except ValueError as exc:
            raise EntradaInvalida(str(exc)) from None
        if any(p.startswith(".") or p == "__MACOSX" for p in partes):
            continue
        out[info.filename] = info
    return out


def ler_membro(z: zipfile.ZipFile, info: zipfile.ZipInfo, limite: int) -> bytes:
    """Lê no máximo `limite` bytes, sem confiar no tamanho declarado no zip."""
    if info.file_size > limite:
        raise EntradaInvalida(f"{info.filename}: {info.file_size} bytes (teto {limite})")
    try:
        with z.open(info) as fh:
            data = fh.read(limite + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as exc:
        raise EntradaInvalida(f"{info.filename}: arquivo corrompido no zip ({type(exc).__name__})") from None
    if len(data) > limite:
        raise EntradaInvalida(f"{info.filename}: maior que o declarado")
    return data


# ---------------------------------------------------------------------------------------------------
# Imagens


def dimensoes(data: bytes) -> tuple[str, int, int]:
    """Formato do PyAV, largura e altura declaradas no cabeçalho (sem decodificar)."""
    if data.startswith(PNG_MAGICO):
        if len(data) < 24 or data[12:16] != b"IHDR":
            raise EntradaInvalida("PNG sem IHDR")
        largura, altura = struct.unpack(">II", data[16:24])
        return "png_pipe", largura, altura
    if data.startswith(JPEG_MAGICO):
        return ("jpeg_pipe", *_dimensoes_jpeg(data))
    raise EntradaInvalida("não é JPEG nem PNG")


def _dimensoes_jpeg(data: bytes) -> tuple[int, int]:
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise EntradaInvalida("JPEG com marcador inválido")
        marcador = data[i + 1]
        if marcador == 0xFF:  # bytes de preenchimento
            i += 1
            continue
        if marcador == 0x01 or 0xD0 <= marcador <= 0xD8:  # marcadores sem segmento
            i += 2
            continue
        if marcador in (0xD9, 0xDA):
            break  # fim da imagem ou início dos dados sem um SOF antes
        tamanho = int.from_bytes(data[i + 2 : i + 4], "big")
        if tamanho < 2:
            raise EntradaInvalida("JPEG com segmento de tamanho inválido")
        if marcador in JPEG_SOF:
            if i + 9 > len(data):
                break
            altura, largura = struct.unpack(">HH", data[i + 5 : i + 9])
            return largura, altura
        i += 2 + tamanho
    raise EntradaInvalida("JPEG sem dimensões")


def decodificar(data: bytes) -> np.ndarray:
    """Imagem RGB (altura, largura, 3) uint8, conferida antes e depois de decodificar, já na orientação de
    exibição (a do EXIF, que o PyAV entrega como rotação) e com no máximo ALTURA_MAX de altura."""
    import av

    from treino.landmarks import preparar_quadro

    formato, largura, altura = dimensoes(data)
    if not (0 < largura <= MAX_LADO and 0 < altura <= MAX_LADO) or largura * altura > MAX_PIXELS:
        raise EntradaInvalida(f"dimensões fora do limite: {largura}×{altura}")
    try:
        with av.open(io.BytesIO(data), format=formato) as container:
            quadro = next(container.decode(video=0))
            if (quadro.width, quadro.height) != (largura, altura):
                raise EntradaInvalida("dimensões decodificadas diferentes das declaradas")
            return preparar_quadro(quadro)
    except EntradaInvalida:
        raise
    except (av.error.FFmpegError, StopIteration, ValueError, OSError) as exc:
        raise EntradaInvalida(f"imagem corrompida: {type(exc).__name__}") from None


Detector = Callable[[np.ndarray], tuple[np.ndarray, str] | None]
"""Recebe a imagem RGB e devolve os 21 pontos (x, y, z) e o lado ("E", "D" ou "?"), ou None sem mão."""


class DetectorMediaPipe:
    """HandLandmarker do MediaPipe em modo imagem, uma mão por foto."""

    def __init__(self, modelo: Path) -> None:
        os.environ.setdefault("GLOG_minloglevel", "2")
        os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mp = mp
        self._det = vision.HandLandmarker.create_from_options(
            vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(modelo)),
                running_mode=vision.RunningMode.IMAGE,
                num_hands=1,
            )
        )

    def __call__(self, rgb: np.ndarray) -> tuple[np.ndarray, str] | None:
        r = self._det.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb))
        if not r.hand_landmarks:
            return None
        pontos = np.array([[p.x, p.y, p.z] for p in r.hand_landmarks[0]], dtype=np.float32)
        lado = "?"
        if r.handedness and r.handedness[0]:
            lado = {"Left": "E", "Right": "D"}.get(r.handedness[0][0].category_name, "?")
        return pontos, lado

    def close(self) -> None:
        self._det.close()


# ---------------------------------------------------------------------------------------------------
# Leitura de cada formato


@dataclass
class Resultado:
    pontos: list[np.ndarray] = field(default_factory=list)
    letra: list[str] = field(default_factory=list)
    lado: list[str] = field(default_factory=list)
    particao: list[str] = field(default_factory=list)
    origem: list[str] = field(default_factory=list)
    proporcao: list[float] = field(default_factory=list)
    """Largura/altura da imagem em que os pontos foram medidos; NaN quando a fonte não diz (pontos prontos)."""
    total: Counter = field(default_factory=Counter)
    """Amostras de cada letra lidas da fonte (com ou sem mão encontrada)."""
    ignorados: Counter = field(default_factory=Counter)
    """Arquivos ou linhas descartados, pelo motivo."""
    sequencias: list[np.ndarray] = field(default_factory=list)
    seq_letra: list[str] = field(default_factory=list)
    seq_fps: list[float] = field(default_factory=list)
    seq_origem: list[str] = field(default_factory=list)

    def adicionar(
        self, pontos: np.ndarray, letra: str, lado: str, particao: str, origem: str, proporcao: float = math.nan
    ) -> None:
        self.pontos.append(pontos.astype(np.float32))
        self.proporcao.append(proporcao)
        self.letra.append(letra)
        self.lado.append(lado)
        self.particao.append(particao)
        self.origem.append(origem)


def _imagens_rotuladas_pastas(nomes: dict[str, zipfile.ZipInfo], res: Resultado) -> Iterator[tuple[str, str, str]]:
    """(membro, letra, partição) de zips com uma pasta por letra: `[<partição>/]<letra>/<arquivo>`."""
    for nome in sorted(nomes):
        partes = PurePosixPath(nome).parts
        if nome.lower().endswith((".heic", ".heif")):
            res.ignorados["heic_sem_leitor"] += 1
            continue
        if not nome.lower().endswith((".jpg", ".jpeg", ".png")):
            res.ignorados["nao_imagem"] += 1
            continue
        letra = rotulo(partes[-2]) if len(partes) >= 2 else None
        if letra is None:
            res.ignorados["rotulo_desconhecido"] += 1
            continue
        particao = partes[-3] if len(partes) >= 3 and partes[-3] in PARTICOES else ""
        yield nome, letra, particao


def original_do_roboflow(arquivo: str) -> str:
    """`foto_jpg.rf.<hash>.jpg` → `foto_jpg`: as cópias aumentadas de uma foto têm o mesmo começo."""
    return arquivo.partition(".rf.")[0]


def _imagens_rotuladas_coco(
    z: zipfile.ZipFile, nomes: dict[str, zipfile.ZipInfo], res: Resultado, um_por_original: bool = False
) -> Iterator[tuple[str, str, str]]:
    """(membro, letra, partição) do export COCO do Roboflow: `<partição>/_annotations.coco.json`."""
    vistos: set[str] = set()
    for particao in PARTICOES:
        info = nomes.get(f"{particao}/_annotations.coco.json")
        if info is None:
            continue
        try:
            dados = json.loads(ler_membro(z, info, MAX_BYTES_JSON))
            categorias = {c["id"]: c["name"] for c in dados["categories"]}
            imagens = {i["id"]: i["file_name"] for i in dados["images"]}
            if not all(isinstance(v, str) for v in (*categorias.values(), *imagens.values())):
                raise EntradaInvalida(f"{info.filename}: nomes que não são texto")
            letras_da_imagem: dict[object, set[str | None]] = {}
            for a in dados["annotations"]:
                letras_da_imagem.setdefault(a["image_id"], set()).add(rotulo(categorias.get(a["category_id"], "")))
        except EntradaInvalida:
            raise
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise EntradaInvalida(f"{info.filename}: COCO inválido ({type(exc).__name__})") from None
        for imagem, arquivo in sorted(imagens.items(), key=lambda kv: str(kv[1])):
            letras = letras_da_imagem.get(imagem, set())
            membro = f"{particao}/{arquivo}"
            if len(PurePosixPath(arquivo).parts) != 1 or membro not in nomes:
                raise EntradaInvalida(f"{info.filename}: arquivo fora da partição ou ausente: {arquivo!r}")
            if len(letras) != 1 or None in letras:
                res.ignorados["rotulo_ausente_ou_ambiguo"] += 1
                continue
            if um_por_original:
                original = original_do_roboflow(arquivo)
                if original in vistos:
                    res.ignorados["copia_aumentada"] += 1
                    continue
                vistos.add(original)
            yield membro, letras.pop(), particao


def extrair_imagens(z: zipfile.ZipFile, fonte: FonteAlfabeto, detector: Detector, log: Callable[[str], None]) -> Resultado:
    res = Resultado()
    nomes = membros(z)
    if fonte.pasta:
        nomes = {n: i for n, i in nomes.items() if fonte.pasta in PurePosixPath(n).parts[:-1]}
    if fonte.formato == "coco":
        rotuladas = list(_imagens_rotuladas_coco(z, nomes, res, fonte.um_por_original))
    else:
        rotuladas = list(_imagens_rotuladas_pastas(nomes, res))
    for n, (membro, letra, particao) in enumerate(rotuladas, 1):
        res.total[letra] += 1
        try:
            rgb = decodificar(ler_membro(z, nomes[membro], MAX_BYTES_IMAGEM))
        except EntradaInvalida:
            res.ignorados["imagem_invalida"] += 1
            continue
        achado = detector(rgb)
        if achado is not None:
            pontos, lado = achado
            if pontos.shape != (N_MAO, 3) or not np.isfinite(pontos).all():
                raise EntradaInvalida("o detector devolveu pontos fora do formato")
            res.adicionar(pontos, letra, lado, particao, membro, rgb.shape[1] / rgb.shape[0])
        if n % 500 == 0:
            log(f"  {n}/{len(rotuladas)} imagens")
    return res


CABECALHO_CSV = ["letra", *(f"{e}{i}" for i in range(N_MAO) for e in "xyz")]


def extrair_csv(z: zipfile.ZipFile) -> Resultado:
    """CSV de pontos prontos (gabiru420): `letra,x0,y0,z0,...,x20,y20,z20`, relativos ao pulso."""
    res = Resultado()
    nomes = membros(z)
    csvs = [n for n in nomes if n.lower().endswith(".csv")]
    if len(csvs) != 1:
        raise EntradaInvalida(f"esperado um CSV no zip, achados {len(csvs)}")
    texto = ler_membro(z, nomes[csvs[0]], MAX_BYTES_CSV).decode("utf-8")
    linhas = csv.reader(io.StringIO(texto))
    if next(linhas, None) != CABECALHO_CSV:
        raise EntradaInvalida("cabeçalho do CSV diferente do esperado")
    for n, linha in enumerate(linhas, 2):
        if n > MAX_LINHAS_CSV + 1:
            raise EntradaInvalida(f"CSV com mais de {MAX_LINHAS_CSV} linhas")
        letra = rotulo(linha[0]) if linha else None
        if len(linha) != len(CABECALHO_CSV) or letra is None:
            res.ignorados["linha_invalida"] += 1
            continue
        res.total[letra] += 1
        try:
            valores = np.array([float(v) for v in linha[1:]], dtype=np.float64)
        except ValueError:
            res.ignorados["linha_invalida"] += 1
            continue
        if not np.isfinite(valores).all() or np.abs(valores).max() > MAX_COORD:
            res.ignorados["linha_invalida"] += 1
            continue
        res.adicionar(valores.reshape(N_MAO, 3), letra, "?", "", f"{csvs[0]}:{n}")
    return res


def _pontos_da_linha(linha: list[str]) -> np.ndarray | None:
    """63 números finitos e com teto, ou None."""
    try:
        valores = np.array([float(v) for v in linha], dtype=np.float64)
    except ValueError:
        return None
    if valores.shape != (N_MAO * 3,) or not np.isfinite(valores).all() or np.abs(valores).max() > MAX_COORD:
        return None
    return valores.reshape(N_MAO, 3)


def extrair_csv_por_letra(z: zipfile.ZipFile) -> Resultado:
    """Um CSV sem cabeçalho por letra (`.../<letra>.csv`), cada linha com os 63 números (x, y, z) da mão."""
    res = Resultado()
    for nome, info in sorted(membros(z).items()):
        if not nome.lower().endswith(".csv"):
            continue
        letra = rotulo(PurePosixPath(nome).stem)
        if letra is None:
            res.ignorados["rotulo_desconhecido"] += 1
            continue
        texto = ler_membro(z, info, MAX_BYTES_CSV).decode("utf-8")
        for n, linha in enumerate(csv.reader(io.StringIO(texto)), 1):
            if n > MAX_LINHAS_CSV:
                raise EntradaInvalida(f"{nome}: mais de {MAX_LINHAS_CSV} linhas")
            res.total[letra] += 1
            pontos = _pontos_da_linha(linha)
            if pontos is None:
                res.ignorados["linha_invalida"] += 1
                continue
            res.adicionar(pontos, letra, "?", "", f"{nome}:{n}")
    return res


def extrair_visuall(z: zipfile.ZipFile) -> Resultado:
    """npz do VisuAll em `.../pontos/letras/<letra>/<arquivo>.npz`, com `tipo` e `maos` (T, 21, 2).

    `sequencia`: uma sequência (letras com movimento). `fotos`: cada quadro é uma foto parada. `janelas`
    (formato sem documentação) e as palavras ficam de fora.
    """
    res = Resultado()
    for nome, info in sorted(membros(z).items()):
        partes = PurePosixPath(nome).parts
        if not (nome.endswith(".npz") and len(partes) >= 3 and partes[-3] == "letras"):
            continue
        letra = rotulo(partes[-2])
        if letra is None:
            res.ignorados["rotulo_desconhecido"] += 1
            continue
        try:
            with np.load(io.BytesIO(ler_membro(z, info, MAX_BYTES_NPZ)), allow_pickle=False) as d:
                tipo = str(d["tipo"]) if "tipo" in d.files else ""
                maos = d["maos"] if "maos" in d.files else None
                fps = float(d["fps"]) if "fps" in d.files else math.nan
        except (ValueError, OSError, KeyError, EOFError, zipfile.BadZipFile) as exc:
            res.ignorados[f"npz_invalido_{type(exc).__name__}"] += 1
            continue
        if tipo == "janelas":
            res.ignorados["janelas"] += 1
            continue
        if (
            tipo not in ("sequencia", "fotos")
            or maos is None
            or maos.ndim != 3
            or maos.shape[1:] != (N_MAO, 2)
            or not 1 <= maos.shape[0] <= MAX_QUADROS
            or maos.dtype.kind != "f"
        ):
            res.ignorados["npz_fora_do_formato"] += 1
            continue
        maos = maos.astype(np.float32)
        finitos = np.isfinite(maos)
        if np.abs(maos[finitos]).max(initial=0.0) > MAX_COORD or np.isinf(maos).any():
            res.ignorados["npz_fora_do_formato"] += 1
            continue
        pontos = np.concatenate([maos, np.full((*maos.shape[:2], 1), np.nan, np.float32)], axis=2)
        if tipo == "sequencia":
            if not (math.isfinite(fps) and 1.0 <= fps <= 240.0):
                res.ignorados["npz_fora_do_formato"] += 1
                continue
            res.total[letra] += 1
            res.sequencias.append(pontos)
            res.seq_letra.append(letra)
            res.seq_fps.append(fps)
            res.seq_origem.append(nome)
        else:
            for q, quadro in enumerate(pontos):
                res.total[letra] += 1
                if finitos[q].all():
                    res.adicionar(quadro, letra, "?", "", f"{nome}:{q}")
    return res


# ---------------------------------------------------------------------------------------------------
# Saída


def saida_dir(base: Path) -> Path:
    return base / "landmarks-alfabeto"


def _salvar_npz(path: Path, **arrays: np.ndarray) -> str:
    tmp = path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, **arrays)
    os.replace(tmp, path)
    return sha256(path)


def salvar(destino: Path, chave: str, fonte: FonteAlfabeto, sha_entrada: str, res: Resultado) -> dict:
    destino.mkdir(parents=True, exist_ok=True)
    arquivos = {}
    if res.pontos:
        arquivos[f"{chave}.npz"] = _salvar_npz(
            destino / f"{chave}.npz",
            pontos=np.stack(res.pontos),
            letra=np.array(res.letra, dtype="<U1"),
            lado=np.array(res.lado, dtype="<U1"),
            particao=np.array(res.particao, dtype="<U5"),
            origem=np.array(res.origem),
            proporcao=np.array(res.proporcao, dtype=np.float32),
        )
    if res.sequencias:
        comprimentos = np.array([len(s) for s in res.sequencias], dtype=np.int64)
        arquivos[f"{chave}-sequencias.npz"] = _salvar_npz(
            destino / f"{chave}-sequencias.npz",
            pontos=np.concatenate(res.sequencias),
            inicio=np.concatenate([[0], np.cumsum(comprimentos)[:-1]]).astype(np.int64),
            comprimento=comprimentos,
            letra=np.array(res.seq_letra, dtype="<U1"),
            fps=np.array(res.seq_fps, dtype=np.float32),
            origem=np.array(res.seq_origem),
        )
    achadas = Counter(res.letra)
    if res.sequencias:
        achadas.update(res.seq_letra)
    info = {
        "nome": fonte.nome,
        "licenca": fonte.licenca,
        "so_local": fonte.so_local,
        "registro": fonte.registro,
        "observacao": fonte.observacao,
        "sha256_entrada": sha_entrada,
        "arquivos": arquivos,
        "amostras": sum(res.total.values()),
        "com_mao": sum(achadas.values()),
        "por_letra": {letra: [achadas[letra], res.total[letra]] for letra in LETRAS if res.total[letra]},
        "ignorados": dict(sorted(res.ignorados.items())),
    }
    _atualizar_manifesto(destino, chave, info)
    return info


def _atualizar_manifesto(destino: Path, chave: str, info: dict) -> None:
    path = destino / "manifesto.json"
    manifesto = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    manifesto = {"versao": VERSAO, "fontes": {**manifesto.get("fontes", {}), chave: info}}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifesto, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def extrair_fonte(
    chave: str,
    base: Path,
    detector: Callable[[], Detector],
    esperados: dict[str, Entry] | None = None,
    log: Callable[[str], None] = print,
) -> dict:
    """Confere, lê e salva uma fonte. `detector` só é criado se a fonte tiver imagens."""
    fonte = FONTES_ALFABETO[chave]
    esperados = entradas_checksum() if esperados is None else esperados
    if fonte.arquivo not in esperados:
        raise EntradaInvalida(f"{fonte.arquivo} sem checksum registrado")
    arquivo = base / "alfabeto" / safe_relative(fonte.arquivo)
    sha_entrada = conferir(arquivo, esperados[fonte.arquivo])
    log(f"{fonte.nome} ({fonte.licenca}): entrada conferida")
    with zipfile.ZipFile(arquivo) as z:
        if fonte.formato == "csv":
            res = extrair_csv(z)
        elif fonte.formato == "csv_por_letra":
            res = extrair_csv_por_letra(z)
        elif fonte.formato == "visuall":
            res = extrair_visuall(z)
        else:
            res = extrair_imagens(z, fonte, detector(), log)
    info = salvar(saida_dir(base), chave, fonte, sha_entrada, res)
    taxa = info["com_mao"] / info["amostras"] if info["amostras"] else 0.0
    log(f"  {info['com_mao']}/{info['amostras']} com mão ({taxa:.0%}); ignorados: {info['ignorados']}")
    return info


def main(argv: list[str]) -> int:
    which = argv[0] if argv else "tudo"
    if which not in (*FONTES_ALFABETO, "tudo"):
        print(f"uso: python -m treino.alfabeto [{'|'.join(FONTES_ALFABETO)}|tudo]")
        return 2
    base = data_dir()
    detectores: list[DetectorMediaPipe] = []

    def criar() -> Detector:
        if not detectores:
            from treino.landmarks import baixar_modelos

            modelo = baixar_modelos(base / "modelos" / "mediapipe")["hand_landmarker.task"]
            detectores.append(DetectorMediaPipe(modelo))
        return detectores[0]

    try:
        for chave in FONTES_ALFABETO:
            if which in (chave, "tudo"):
                extrair_fonte(chave, base, criar)
    finally:
        for d in detectores:
            d.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
