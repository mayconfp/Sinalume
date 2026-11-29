"""LIBRAS-EQT-UECE: só os sinais isolados do mapa saem do zip, com nomes gerados aqui."""

import zipfile

import pytest

from treino.extrair import extrair_membros
from treino.dados import carregar_divisao, grupo_de, rotular
from treino.rotulos import Amostra, amostra_eqt, eqt_isolado, mapa

RAIZ = "Libras-EQT-UECE (RGB)"


def test_mapa_separa_isolados_frases_e_a_conferir():
    m = mapa("eqt")
    assert len(m["isolados"]) == 45 and len(m["a_conferir"]) == 17 and len(m["frases"]) == 116
    assert not set(m["isolados"]) & set(m["frases"]) and not set(m["isolados"]) & set(m["a_conferir"])
    assert m["isolados"]["99_Oscilar."] == m["isolados"]["114_Oscilar."] == "OSCILAR"
    assert set(m["pessoas"].values()) == {f"eqt-0{i}" for i in range(1, 6)}
    assert m["pessoas"]["INFORMANTE 5 "] == "eqt-05"  # pasta com espaço no fim


def test_amostra_do_eqt_com_pessoa_pseudonima():
    a = amostra_eqt(f"{RAIZ}/91_Faltar./INFORMANTE 2/IMG_2081.mp4")
    assert a == Amostra("eqt", "Faltar.", "eqt-02", "91-IMG_2081")
    assert eqt_isolado(f"{RAIZ}/91_Faltar./INFORMANTE 2/IMG_2081.mp4")
    assert not eqt_isolado(f"{RAIZ}/116_Eu estou sem luz./INFORMANTE 2/IMG_1.mp4")  # frase
    assert not eqt_isolado(f"{RAIZ}/103_Não sei./INFORMANTE 2/IMG_1.mp4")  # a conferir


@pytest.mark.parametrize(
    "caminho",
    [
        f"{RAIZ}/91_Faltar./INFORMANTE 9/IMG_1.mp4",  # informante fora do mapa
        f"{RAIZ}/91_Faltar./INFORMANTE 2/x.mp4",
        f"{RAIZ}/../91_Faltar./INFORMANTE 2/IMG_1.mp4",
        "outra/91_Faltar./INFORMANTE 2/IMG_1.mp4",
    ],
)
def test_nome_fora_do_padrao_do_eqt_para(caminho):
    with pytest.raises(ValueError):
        amostra_eqt(caminho)


def test_membros_saem_com_nome_gerado_e_so_os_aceitos(tmp_path):
    z = tmp_path / "eqt.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(f"{RAIZ}/91_Faltar./INFORMANTE 2/IMG_1.mp4", b"a")
        zf.writestr(f"{RAIZ}/116_Eu estou sem luz./INFORMANTE 2/IMG_2.mp4", b"b")
    membros = extrair_membros(z, tmp_path / "tmp", eqt_isolado)
    assert [(p.name, n) for p, n in membros] == [("video_00000.mp4", f"{RAIZ}/91_Faltar./INFORMANTE 2/IMG_1.mp4")]
    assert membros[0][0].read_bytes() == b"a"
    assert sorted(p.name for p in (tmp_path / "tmp").iterdir()) == ["video_00000.mp4"]  # nada com o nome do zip


def test_membro_com_caminho_inseguro_para_a_extracao(tmp_path):
    z = tmp_path / "eqt.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../fora.mp4", b"x")
    with pytest.raises(ValueError):
        extrair_membros(z, tmp_path / "tmp", lambda _: True)
    assert not (tmp_path / "fora.mp4").exists()


# --- Rótulos aprovados na fase 9 ----------------------------------------------------------------------


def meta_eqt(pasta="91_Faltar.", img="IMG_2081", pessoa="INFORMANTE 2"):
    num, rotulo = pasta.split("_", 1)
    return {
        "origem": "eqt",
        "sinal": rotulo,
        "sinalizador": "eqt-02",
        "detalhe": f"{num}-{img}",
        "video": f"Libras-EQT-UECE (RGB).zip/{RAIZ}/{pasta}/{pessoa}/{img}.mp4",
    }


def test_eqt_vira_a_glosa_do_mapa_e_oscilar_junta_as_duas_pastas():
    assert rotular(meta_eqt())["sinal"] == "FALTAR"
    assert rotular(meta_eqt("99_Oscilar."))["sinal"] == rotular(meta_eqt("114_Oscilar."))["sinal"] == "OSCILAR"


def test_copias_da_lista_excluir_ficam_de_fora():
    copia = meta_eqt("97_Rua.", "IMG_4205", "INFORMANTE 5")
    assert rotular(copia) is None
    assert rotular(copia, excluir=False)["sinal"] == "RUA"
    assert rotular(meta_eqt("97_Rua.", "IMG_4204", "INFORMANTE 5"))["sinal"] == "RUA"  # o original fica
    ifce = {"origem": "ifce", "sinal": "COMPUTADOR", "sinalizador": "ifce-03", "detalhe": "R3",
            "video": "Computador/Daniel_Computador_R3.mp4"}
    assert rotular(ifce) is None and rotular({**ifce, "video": "Computador/Daniel_Computador_R1.mp4"}) == {
        **ifce, "video": "Computador/Daniel_Computador_R1.mp4"}


def test_synae_so_teste_externo_nos_sinais_do_treino():
    m = {"origem": "synae", "sinal": "Bom dia", "sinalizador": "synae", "detalhe": "20725204", "video": "20725204/Bom dia.mp4"}
    r = rotular(m)
    assert (r["sinal"], r["sinalizador"]) == ("BOM-DIA", "synae-02")
    assert grupo_de(r, carregar_divisao()) == "externo"
    assert rotular({**m, "sinal": "Ouvinte"}) is None  # não está no treino: nunca vira classe
    assert set(mapa("synae")["a_conferir_com_pessoa_fluente"]) == {"Banco", "5"}
