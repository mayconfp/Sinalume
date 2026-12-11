"""Extração do alfabeto manual: formatos das fontes e entradas maliciosas (zip, imagem, CSV, npz)."""

import io
import json
import struct
import zipfile
import zlib
from pathlib import Path

import av
import numpy as np
import pytest

from treino import alfabeto as A
from treino.fontes import Entry
from treino.manifesto import sha256


def png(largura: int = 8, altura: int = 8, declarar: tuple[int, int] | None = None) -> bytes:
    """PNG RGB de verdade (cinza). `declarar` muda só as dimensões do cabeçalho (bomba)."""

    def chunk(tipo: bytes, dados: bytes) -> bytes:
        return struct.pack(">I", len(dados)) + tipo + dados + struct.pack(">I", zlib.crc32(tipo + dados))

    w, h = declarar or (largura, altura)
    linhas = b"".join(b"\0" + b"\x80" * (3 * largura) for _ in range(altura))
    return (
        A.PNG_MAGICO
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(linhas))
        + chunk(b"IEND", b"")
    )


def jpeg(largura: int = 16, altura: int = 16) -> bytes:
    ctx = av.CodecContext.create("mjpeg", "w")
    ctx.width, ctx.height, ctx.pix_fmt = largura, altura, "yuvj420p"
    quadro = av.VideoFrame.from_ndarray(np.full((altura, largura, 3), 120, np.uint8), format="rgb24")
    pacotes = ctx.encode(quadro.reformat(format="yuvj420p")) + ctx.encode(None)
    return b"".join(bytes(p) for p in pacotes)


def criar_zip(path: Path, arquivos: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for nome, dados in arquivos.items():
            z.writestr(nome, dados)
    return path


def entrada(path: Path, nome: str) -> dict[str, Entry]:
    return {nome: Entry(sha256(path), path.stat().st_size, nome)}


PONTOS = np.linspace(0, 1, 63, dtype=np.float32).reshape(21, 3)


class DetectorFalso:
    """Acha a mão em toda imagem, menos nas de 10 px de largura."""

    def __init__(self):
        self.chamadas = 0
        self.formas = []

    def __call__(self, rgb):
        self.chamadas += 1
        assert rgb.dtype == np.uint8 and rgb.ndim == 3 and rgb.shape[2] == 3
        self.formas.append(rgb.shape)
        return None if rgb.shape[1] == 10 else (PONTOS, "D")


def extrair(base: Path, chave: str, arquivos: dict[str, bytes], detector=None):
    fonte = A.FONTES_ALFABETO[chave]
    path = criar_zip(base / "alfabeto" / fonte.arquivo, arquivos)
    det = detector or DetectorFalso()
    return A.extrair_fonte(chave, base, lambda: det, entrada(path, fonte.arquivo), log=lambda *_: None)


# --- formatos ----------------------------------------------------------------------------------------


def test_pastas_com_particao_e_sem_mao(base):
    info = extrair(
        base,
        "larissa",
        {
            "train/A/1.png": png(),
            "train/A/2.png": png(10, 8),  # sem mão
            "test/B/3.jpg": jpeg(),
            "test/b/4.png": png(),  # minúscula vale
            "train/Ç/5.png": png(),
            "train/NADA/6.png": png(),
            "train/A/leia.txt": b"x",
            ".gitattributes": b"*",
        },
    )
    assert info["amostras"] == 5 and info["com_mao"] == 4
    assert info["por_letra"] == {"A": [1, 2], "B": [2, 2], "Ç": [1, 1]}
    assert info["ignorados"] == {"nao_imagem": 1, "rotulo_desconhecido": 1}
    d = np.load(base / "landmarks-alfabeto" / "larissa.npz")
    assert d["pontos"].shape == (4, 21, 3) and d["pontos"].dtype == np.float32
    assert sorted(d["letra"]) == ["A", "B", "B", "Ç"]
    assert set(d["particao"]) == {"train", "test"} and set(d["lado"]) == {"D"}
    assert set(d.files) == {"pontos", "letra", "lado", "particao", "origem", "proporcao"}  # nada de imagem nem rosto
    assert sorted(d["proporcao"].tolist()) == [1.0, 1.0, 1.0, 1.0]
    manifesto = json.loads((base / "landmarks-alfabeto" / "manifesto.json").read_text(encoding="utf-8"))
    assert manifesto["fontes"]["larissa"]["licenca"] == "Apache-2.0"
    assert manifesto["fontes"]["larissa"]["arquivos"]["larissa.npz"] == sha256(base / "landmarks-alfabeto" / "larissa.npz")


def jpeg_com_exif(orientacao: int, largura: int = 16, altura: int = 8) -> bytes:
    """JPEG com um segmento APP1 (EXIF) só com a tag de orientação (0x0112)."""
    tiff = b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", 1) + struct.pack("<HHIHH", 0x0112, 3, 1, orientacao, 0)
    tiff += struct.pack("<I", 0)
    app1 = b"Exif\0\0" + tiff
    dados = jpeg(largura, altura)
    return dados[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + dados[2:]


def test_foto_girada_pelo_exif_chega_de_pe_ao_detector(base):
    det = DetectorFalso()
    extrair(base, "larissa", {"train/A/1.jpg": jpeg_com_exif(8), "train/A/2.jpg": jpeg_com_exif(1)}, det)
    assert det.formas == [(16, 8, 3), (8, 16, 3)]  # a girada vira retrato; a normal fica como está
    d = np.load(base / "landmarks-alfabeto" / "larissa.npz")
    assert d["proporcao"].tolist() == [0.5, 2.0]


def test_so_a_pasta_original_e_heic_sem_leitor(base):
    raiz = "repo-x/"
    info = extrair(
        base,
        "benchmarking",
        {
            raiz + "alfabeto_libras_dataset/a/1.jpg": jpeg(),
            raiz + "alfabeto_libras_dataset/a/2.HEIC": b"\0\0\0\x18ftypheic",
            raiz + "alfabeto_libras_dataset/h e k/3.jpg": jpeg(),  # duas letras na mesma pasta
            raiz + "aumentado/a/4.jpg": jpeg(),  # cópia aumentada: fora
            raiz + "README.md": b"x",
        },
    )
    assert info["por_letra"] == {"A": [1, 1]}
    assert info["ignorados"] == {"heic_sem_leitor": 1, "rotulo_desconhecido": 1}


def test_coco_do_roboflow(base):
    def anot(imagens, anotacoes):
        cats = [{"id": 0, "name": "letras"}, {"id": 1, "name": "A"}, {"id": 2, "name": "D1"}, {"id": 3, "name": "D2"}]
        return json.dumps({"categories": cats, "images": imagens, "annotations": anotacoes}).encode()

    info = extrair(
        base,
        "elainesilva",
        {
            "train/_annotations.coco.json": anot(
                [{"id": 1, "file_name": "a.jpg"}, {"id": 2, "file_name": "d.jpg"}, {"id": 3, "file_name": "x.jpg"}],
                [{"image_id": 1, "category_id": 1}, {"image_id": 2, "category_id": 3}, {"image_id": 3, "category_id": 1},
                 {"image_id": 3, "category_id": 2}],
            ),  # fmt: skip
            "train/a.jpg": jpeg(),
            "train/d.jpg": jpeg(),
            "train/x.jpg": jpeg(),
            "valid/_annotations.coco.json": anot([{"id": 1, "file_name": "s.png"}], []),
            "valid/s.png": png(),
        },
    )
    assert info["por_letra"] == {"A": [1, 1], "D": [1, 1]}  # D2 vira D
    assert info["ignorados"] == {"rotulo_ausente_ou_ambiguo": 2}  # duas letras numa imagem; sem anotação


def test_coco_aumentado_fica_uma_copia_por_original(base):
    cats = [{"id": 1, "name": "B"}]
    nomes = ["f1_jpg.rf.aaa.jpg", "f1_jpg.rf.bbb.jpg", "f2_jpg.rf.ccc.jpg", "f1_jpg.rf.ddd.jpg"]
    arquivos = {
        "train/_annotations.coco.json": json.dumps(
            {
                "categories": cats,
                "images": [{"id": i, "file_name": n} for i, n in enumerate(nomes[:3])],
                "annotations": [{"image_id": i, "category_id": 1} for i in range(3)],
            }
        ).encode(),
        # A mesma foto original também na validação: conta como cópia (não vaza entre partições).
        "valid/_annotations.coco.json": json.dumps(
            {"categories": cats, "images": [{"id": 0, "file_name": nomes[3]}], "annotations": [{"image_id": 0, "category_id": 1}]}
        ).encode(),
        **{f"train/{n}": jpeg() for n in nomes[:3]},
        f"valid/{nomes[3]}": jpeg(),
    }
    info = extrair(base, "rf_daniel", arquivos)
    assert info["por_letra"] == {"B": [2, 2]}
    assert info["ignorados"] == {"copia_aumentada": 2}
    assert A.original_do_roboflow("x_jpg.rf.123.jpg") == "x_jpg"
    assert A.original_do_roboflow("sem_marca.jpg") == "sem_marca.jpg"


def test_csv_de_pontos_prontos(base):
    def linha(letra, valores):
        return ",".join([letra, *map(str, valores)])

    ok = np.round(np.linspace(-1, 1, 63), 4)
    texto = "\n".join(
        [
            ",".join(A.CABECALHO_CSV),
            linha("A", ok),
            linha("Y", ok),
            linha("A", [*ok[:-1], "nan"]),
            linha("A", [*ok[:-1], "inf"]),
            linha("A", [*ok[:-1], "1e9"]),
            linha("A", ok[:-1]),  # coluna a menos
            linha("ZZ", ok),
            linha("B", [*ok[:-1], "abc"]),
        ]
    )
    info = extrair(base, "gabiru420", {"dataset_libras.csv": texto.encode()})
    assert info["com_mao"] == 2 and info["ignorados"] == {"linha_invalida": 6}
    d = np.load(base / "landmarks-alfabeto" / "gabiru420.npz")
    np.testing.assert_allclose(d["pontos"][0].ravel(), ok, atol=1e-6)


def test_csv_com_cabecalho_diferente_e_recusado(base):
    with pytest.raises(A.EntradaInvalida, match="cabeçalho"):
        extrair(base, "gabiru420", {"d.csv": b"letra,x0\nA,0\n"})


def npz(**arrays) -> bytes:
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    return buf.getvalue()


def test_visuall_sequencias_fotos_e_janelas(base):
    raiz = "repo-x/computer/treino/pontos/"
    seq = np.random.default_rng(0).uniform(0, 1, (90, 21, 2)).astype(np.float16)
    fotos = np.random.default_rng(1).uniform(0, 1, (3, 21, 2)).astype(np.float16)
    fotos[1, 0, 0] = np.nan  # quadro sem mão
    info = extrair(
        base,
        "visuall",
        {
            raiz + "letras/J/1.npz": npz(versao=np.int32(1), tipo=np.str_("sequencia"), maos=seq, fps=np.float64(30)),
            raiz + "letras/A/2.npz": npz(versao=np.int32(1), tipo=np.str_("fotos"), maos=fotos),
            raiz + "letras/K/3.npz": npz(versao=np.int32(1), tipo=np.str_("janelas"), janelas=np.zeros((5, 420))),
            raiz + "palavras/SURDO/4.npz": npz(tipo=np.str_("sequencia"), maos=seq, fps=np.float64(30)),
        },
    )
    assert info["por_letra"] == {"A": [2, 3], "J": [1, 1]}
    assert info["ignorados"] == {"janelas": 1}
    s = np.load(base / "landmarks-alfabeto" / "visuall-sequencias.npz")
    assert s["pontos"].shape == (90, 21, 3) and np.isnan(s["pontos"][..., 2]).all()  # sem z
    assert list(s["inicio"]) == [0] and list(s["comprimento"]) == [90] and list(s["letra"]) == ["J"]
    assert np.load(base / "landmarks-alfabeto" / "visuall.npz")["pontos"].shape == (2, 21, 3)


def test_manifesto_acumula_as_fontes(base):
    extrair(base, "larissa", {"train/A/1.png": png()})
    extrair(base, "gabrielbraga", {"dataset/B/1.png": png()})
    manifesto = json.loads((base / "landmarks-alfabeto" / "manifesto.json").read_text(encoding="utf-8"))
    assert manifesto["versao"] == A.VERSAO and set(manifesto["fontes"]) == {"larissa", "gabrielbraga"}


def test_fontes_registradas():
    esperados = A.entradas_checksum()
    for f in A.FONTES_ALFABETO.values():
        assert f.arquivo in esperados and len(esperados[f.arquivo].digest) == 64
        assert f.registro.startswith("https://")
        assert f.licenca in {"CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0", "ODbL-1.0", "GPL-3.0"}  # sem NC, ND nem desconhecida
        assert f.so_local == f.licenca.startswith("GPL")  # copyleft: só treino local
    assert not A.LETRAS_COM_MOVIMENTO - set(A.LETRAS) and len(A.LETRAS) == 27


# --- entradas maliciosas -------------------------------------------------------------------------------


def test_sha256_errado_e_recusado_antes_de_abrir(base):
    fonte = A.FONTES_ALFABETO["larissa"]
    path = criar_zip(base / "alfabeto" / fonte.arquivo, {"train/A/1.png": png()})
    errado = {fonte.arquivo: Entry("0" * 64, path.stat().st_size, fonte.arquivo)}
    det = DetectorFalso()
    with pytest.raises(A.EntradaInvalida, match="SHA-256"):
        A.extrair_fonte("larissa", base, lambda: det, errado, log=lambda *_: None)
    tamanho_errado = {fonte.arquivo: Entry(sha256(path), 1, fonte.arquivo)}
    with pytest.raises(A.EntradaInvalida, match="tamanho"):
        A.extrair_fonte("larissa", base, lambda: det, tamanho_errado, log=lambda *_: None)
    with pytest.raises(A.EntradaInvalida, match="sem checksum"):
        A.extrair_fonte("larissa", base, lambda: det, {}, log=lambda *_: None)
    assert det.chamadas == 0 and not (base / "landmarks-alfabeto").exists()


@pytest.mark.parametrize("nome", ["../fora/A/1.png", "/abs/A/1.png", "train/../../A/1.png", "C:/A/1.png"])
def test_zip_com_caminho_inseguro_e_recusado(base, nome):
    with pytest.raises(A.EntradaInvalida, match="inseguro"):
        extrair(base, "larissa", {"train/A/ok.png": png(), nome: png()})


def test_zip_com_arquivos_demais_e_recusado(base, monkeypatch):
    monkeypatch.setattr(A, "MAX_ARQUIVOS", 3)
    with pytest.raises(A.EntradaInvalida, match="teto"):
        extrair(base, "larissa", {f"train/A/{i}.png": png() for i in range(4)})


def test_membro_maior_que_o_teto_e_ignorado(base, monkeypatch):
    monkeypatch.setattr(A, "MAX_BYTES_IMAGEM", 200)
    grande = png(64, 64)
    assert len(grande) > 200
    info = extrair(base, "larissa", {"train/A/1.png": png(), "train/A/2.png": grande})
    assert info["com_mao"] == 1 and info["ignorados"] == {"imagem_invalida": 1}


def test_membro_lido_com_teto_mesmo_com_tamanho_declarado(tmp_path):
    path = criar_zip(tmp_path / "z.zip", {"a.bin": b"x" * 1000})
    with zipfile.ZipFile(path) as z:
        with pytest.raises(A.EntradaInvalida, match="teto"):
            A.ler_membro(z, z.getinfo("a.bin"), 100)
        info = z.getinfo("a.bin")
        info.file_size = 10  # declara menos do que tem: o CRC não fecha e o arquivo é recusado, sem derrubar tudo
        with pytest.raises(A.EntradaInvalida, match="corrompido"):
            A.ler_membro(z, info, 100)


def test_imagem_corrompida_no_zip_e_ignorada(base):
    fonte = A.FONTES_ALFABETO["larissa"]
    path = base / "alfabeto" / fonte.arquivo
    criar_zip(path, {"train/A/1.png": png(), "train/A/2.png": png(16, 16)})
    bruto = bytearray(path.read_bytes())
    i = bruto.rindex(A.PNG_MAGICO)  # só o segundo PNG (armazenado sem compressão)
    bruto[i + 40] ^= 0xFF  # o CRC do zip deixa de bater
    path.write_bytes(bytes(bruto))
    det = DetectorFalso()
    info = A.extrair_fonte("larissa", base, lambda: det, entrada(path, fonte.arquivo), log=lambda *_: None)
    assert info["com_mao"] == 1 and info["ignorados"] == {"imagem_invalida": 1}


@pytest.mark.parametrize(
    "dados",
    [
        b"#!/bin/sh\nrm x\n",  # não é imagem, mesmo com a extensão .png
        b"PK\x03\x04" + b"\0" * 40,  # zip disfarçado
        b"GIF89a" + b"\0" * 20,
        A.PNG_MAGICO + b"\0" * 4,  # PNG truncado
        b"\xff\xd8\xff\xd9",  # JPEG sem SOF
        b"\xff\xd8\xff\xe0\x00\x01",  # segmento de tamanho inválido
        png(declarar=(60_000, 60_000)),  # bomba: 3,6 bilhões de pixels declarados
        png(declarar=(9_000, 1)),  # lado acima do teto
        png(declarar=(0, 8)),
    ],
)
def test_imagem_maliciosa_nao_chega_ao_detector(base, dados):
    det = DetectorFalso()
    info = extrair(base, "larissa", {"train/A/ok.png": png(), "train/A/ruim.png": dados}, det)
    assert info["com_mao"] == 1 and info["ignorados"] == {"imagem_invalida": 1}
    assert det.chamadas == 1


def test_dimensoes_do_jpeg_sem_decodificar():
    assert A.dimensoes(jpeg(32, 24)) == ("jpeg_pipe", 32, 24)
    assert A.dimensoes(png(5, 7)) == ("png_pipe", 5, 7)


@pytest.mark.parametrize(
    "coco",
    [
        b"{nao e json",
        json.dumps({"categories": [], "images": []}).encode(),  # sem annotations
        json.dumps({"categories": [{"id": 1, "name": 5}], "images": [], "annotations": []}).encode(),
        json.dumps({"categories": "x", "images": [], "annotations": []}).encode(),
        json.dumps(
            {"categories": [], "images": [], "annotations": [{"image_id": [1], "category_id": 1}]}
        ).encode(),  # id que não é hashable
        json.dumps(
            {"categories": [{"id": 1, "name": "A"}], "images": [{"id": 1, "file_name": "../../x.jpg"}],
             "annotations": [{"image_id": 1, "category_id": 1}]}
        ).encode(),  # fmt: skip
        json.dumps(
            {"categories": [{"id": 1, "name": "A"}], "images": [{"id": 1, "file_name": "nao-existe.jpg"}],
             "annotations": [{"image_id": 1, "category_id": 1}]}
        ).encode(),  # fmt: skip
    ],
)
def test_coco_malicioso_e_recusado(base, coco):
    with pytest.raises(A.EntradaInvalida):
        extrair(base, "elainesilva", {"train/_annotations.coco.json": coco, "train/a.jpg": jpeg()})


def test_npz_com_pickle_ou_fora_do_formato_e_ignorado(base):
    raiz = "r/computer/treino/pontos/letras/"
    buf = io.BytesIO()
    np.savez(buf, tipo=np.array(["sequencia"], dtype=object), maos=np.array([object()], dtype=object))
    info = extrair(
        base,
        "visuall",
        {
            raiz + "J/pickle.npz": buf.getvalue(),  # objeto Python: só abre com allow_pickle
            raiz + "J/forma.npz": npz(tipo=np.str_("sequencia"), maos=np.zeros((10, 20, 2)), fps=np.float64(30)),
            raiz + "J/longa.npz": npz(tipo=np.str_("sequencia"), maos=np.zeros((5000, 21, 2)), fps=np.float64(30)),
            raiz + "J/fps.npz": npz(tipo=np.str_("sequencia"), maos=np.zeros((10, 21, 2)), fps=np.float64(1e9)),
            raiz + "J/inf.npz": npz(tipo=np.str_("fotos"), maos=np.full((1, 21, 2), np.inf)),
            raiz + "J/grande.npz": npz(tipo=np.str_("fotos"), maos=np.full((1, 21, 2), 1e6)),
            raiz + "J/lixo.npz": b"PK\x03\x04 isto nao e npz",
            raiz + "J/ok.npz": npz(tipo=np.str_("sequencia"), maos=np.zeros((10, 21, 2)), fps=np.float64(30)),
        },
    )
    assert info["com_mao"] == 1 and info["por_letra"] == {"J": [1, 1]}
    assert sum(info["ignorados"].values()) == 7


def test_detector_com_saida_fora_do_formato_para_tudo(base):
    with pytest.raises(A.EntradaInvalida, match="detector"):
        extrair(base, "larissa", {"train/A/1.png": png()}, detector=lambda rgb: (np.zeros((5, 3)), "D"))


def test_csv_por_letra(base):
    ok = ",".join(map(str, np.round(np.linspace(0, 1, 63), 4)))
    info = extrair(
        base,
        "librasign",
        {
            "landmarks/A.csv": f"{ok}\n{ok}\n".encode(),
            "landmarks/Z.csv": f"{ok}\n{ok[:-7]}\n{ok.replace('0.0', 'nan', 1)}\n".encode(),
            "landmarks/nenhum.csv": f"{ok}\n".encode(),
            "leia.txt": b"x",
        },
    )
    assert info["por_letra"] == {"A": [2, 2], "Z": [1, 3]} and info["so_local"] is True
    assert info["ignorados"] == {"linha_invalida": 2, "rotulo_desconhecido": 1}
