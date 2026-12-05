"""Os pesos do classificador no formato que o navegador lê (docs/machine-learning.md).

Montado em memória a partir do modelo já carregado (os `.npz` conferidos pelo SHA-256 no startup); nada
novo vai para o disco. Formato `SGW1`, little-endian:

    4 bytes   mágico "SGW1"
    u16       versão do formato (1)
    u16       versão da normalização
    u16       versão do rosto
    u16       quadros por janela
    u32       tamanho do cabeçalho JSON (UTF-8)
    JSON      classes, "nenhum", peso da fusão, limite, arquitetura e atribuição dos datasets
    0 a 3     bytes zero, para os pesos começarem em múltiplo de 4
    float32   os pesos, numa ordem fixa: para cada modelo (mãos e depois rosto), a média, o desvio, e por
              camada W_ih, W_hh, b_ih e b_hh (portas na ordem do PyTorch: r, z, n), e por fim a saída
              (peso e viés)

O leitor do navegador (`frontend/src/signs/classificador.ts`) confere o tamanho exato a partir da
arquitetura do JSON. Só modelo com todas as licenças na lista fechada vai ao navegador.
"""

import json
import struct

import numpy as np

from src.module.signs.gru import GRU, Classificador

MAGICO = b"SGW1"
VERSAO = 1
CABECALHO = struct.Struct("<4sHHHHI")
LICENCAS_REDISTRIBUIVEIS = frozenset({"CC-BY-4.0", "CC0-1.0"})
"""Licenças que permitem entregar os pesos a quem usa o app. Uma fonte NC, sem licença ou com dado de
usuário do Sinalume (o dataset próprio) deixa o modelo só no servidor."""


def pode_ir_ao_navegador(modelo: Classificador) -> bool:
    return bool(modelo.licencas) and all(lic.licenca in LICENCAS_REDISTRIBUIVEIS for lic in modelo.licencas)


def atribuicao(modelo: Classificador) -> str:
    return "; ".join(f"{lic.nome} ({lic.licenca}, {lic.registro})" for lic in modelo.licencas)


def _arrays(gru: GRU) -> list[np.ndarray]:
    saida = [gru.media, gru.desvio]
    for camada in gru.camadas:
        saida.extend(camada)
    return [*saida, gru.saida_w, gru.saida_b]


def _arquitetura(gru: GRU) -> dict[str, int]:
    return {"oculto": int(gru.camadas[0][1].shape[1]), "camadas": len(gru.camadas), "n_atributos": gru.n_atributos}


def montar(modelo: Classificador) -> bytes:
    """O arquivo inteiro. Determinístico: o mesmo modelo dá sempre os mesmos bytes."""
    meta = {
        "classes": list(modelo.classes),
        "nenhum": modelo.nenhum,
        "peso_rosto": modelo.peso_rosto,
        "limite": modelo.limite,
        "maos": _arquitetura(modelo.maos),
        "rosto": _arquitetura(modelo.rosto),
        "atribuicao": atribuicao(modelo),
    }
    texto = json.dumps(meta, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    inicio = CABECALHO.size + len(texto)
    folga = b"\0" * (-inicio % 4)
    cabecalho = CABECALHO.pack(
        MAGICO, VERSAO, modelo.versao_normalizacao, modelo.versao_rosto, modelo.n_quadros, len(texto)
    )
    pesos = b"".join(
        np.ascontiguousarray(a, dtype="<f4").tobytes() for gru in (modelo.maos, modelo.rosto) for a in _arrays(gru)
    )
    return cabecalho + texto + folga + pesos
