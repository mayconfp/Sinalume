"""Relatório da fase 11: critérios e regra do rosto aplicados exatamente como registrados."""

import json

from treino.comparar import CONFIGS, pasta, relatorio


def metricas(acc, outra, f1, loso=None, eqt=True):
    crit = {"acuracia": acc, "outra_base": outra, "f1_macro": f1, "amostras": 300, "classes": 30,
            "erros_outra_base": 0, "erros_entre_sinais": 0}
    return {
        "criterio": {"gru": crit, "rf": crit},
        "treino_vs_validacao": {"treino": 0.99, "validacao": 0.9},
        "eqt": {"acuracia": 0.5, "f1_macro": 0.5, "fracao_eqt_em_outra_base": 0.1,
                "fracao_minds_ifce_virando_eqt": 0.2, "por_sinal": {"FALTAR": 0.5}} if eqt else None,
        "synae": [{"video": "20725204/Bom dia.mp4", "real": "BOM-DIA", "previsto": "BOM-DIA", "acertou": True}],
        "loso": loso,
        "tempo_s": 60,
    }


def gravar(base, nome, seed, m):
    c = next(c for c in CONFIGS if c.nome == nome)
    p = pasta(base, c, seed)
    p.mkdir(parents=True)
    (p / "metricas.json").write_text(json.dumps(m), encoding="utf-8")


def loso(eqt_01):
    return {"pessoas": ["minds-01", "eqt-01"], "so_sinais": [0.8, eqt_01]}


def test_criterios_e_regra_do_rosto(tmp_path):
    for s in (0, 1):
        gravar(tmp_path, "v3-base", s, metricas(0.834, 0.19, 0.80, eqt=False))
        gravar(tmp_path, "cc-by", s, metricas(0.83, 0.18, 0.81, eqt=False))  # passa
        gravar(tmp_path, "cc-by+rosto", s, metricas(0.81, 0.18, 0.81, eqt=False))  # acurácia abaixo de 81,4%
        gravar(tmp_path, "gratuito", s, metricas(0.82, 0.20, 0.81, loso(0.6)))  # outra base subiu
        gravar(tmp_path, "gratuito+rosto", s, metricas(0.82, 0.18, 0.79, loso(0.5)))  # F1 caiu
    texto = relatorio(tmp_path, 2)
    linhas = {x.split("|")[1].strip(): x for x in texto.splitlines() if x.startswith("| ") and "passou" in x}
    assert "**passou**" in linhas["cc-by"]
    assert "**não passou**" in linhas["cc-by+rosto"] and "81.0% **não**" in linhas["cc-by+rosto"]
    assert "**não passou**" in linhas["gratuito"] and "20.0% **não**" in linhas["gratuito"]
    assert "**não passou**" in linhas["gratuito+rosto"] and "79.0% **não**" in linhas["gratuito+rosto"]
    # Rosto: a média das pessoas cai (0,70 → 0,65) e o pior sinalizador piora: a condição não é cumprida.
    assert "**Condição da regra do rosto: não cumprida.**" in texto
    assert "LOSO do EQT" in texto and "Erros do EQT na base errada" in texto


def test_rosto_vira_padrao_so_se_melhora_a_media_sem_piorar_o_pior(tmp_path):
    for s in (0, 1):
        gravar(tmp_path, "v3-base", s, metricas(0.834, 0.19, 0.80, eqt=False))
        gravar(tmp_path, "gratuito", s, metricas(0.82, 0.18, 0.81, loso(0.6)))
        gravar(tmp_path, "gratuito+rosto", s, metricas(0.82, 0.18, 0.81, loso(0.7)))
    assert "**Condição da regra do rosto: cumprida.**" in relatorio(tmp_path, 2)
