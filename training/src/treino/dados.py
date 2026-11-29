"""Carrega os landmarks conferidos pelo manifesto e monta os conjuntos de treino, validação e teste."""

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from treino.aumento import Molde, maos_paradas, moldes_do_video
from treino.config import TRAINING_ROOT, landmarks_dir
from treino.landmarks import N_BLENDSHAPES
from treino.normalizar import (
    N_ATRIBUTOS,
    N_ATRIBUTOS_ROSTO_V2,
    N_QUADROS,
    SequenciaVazia,
    analisar,
    atributos_rosto,
    normalizar,
    trechos_sem_maos,
)
from treino.rotulos import NENHUM, mapa

GRUPOS = ("treino", "validacao", "teste", "webcam_sinais", "externo")
"""`externo`: teste externo (Synae), nunca no treino nem na validação."""
N_ATRIBUTOS_ROSTO = N_BLENDSHAPES + 1
"""Por quadro, com --rosto: os 52 blendshapes e o indicador de rosto detectado."""


@dataclass
class Conjunto:
    x: list[np.ndarray] = field(default_factory=list)
    y: list[str] = field(default_factory=list)
    sinalizador: list[str] = field(default_factory=list)
    origem: list[str] = field(default_factory=list)
    """minds, ifce, eqt, synae, webcam, ou <dataset>-repouso para os trechos de "nenhum sinal" tirados
    dos vídeos."""
    video: list[str] = field(default_factory=list)
    """O vídeo de origem (nome na fonte), para o relatório vídeo a vídeo do teste externo."""
    parada: list[tuple[bool, bool]] = field(default_factory=list)
    """Para o aumento: cada mão ficou quase parada o clipe inteiro (ver treino.aumento)."""
    moldes: list[list[Molde]] = field(default_factory=list)
    """Para o aumento: as mãos em repouso que a normalização tirou do vídeo."""

    def add(self, x, y, sinalizador, origem, parada=(False, False), moldes=(), video=""):
        self.video.append(video)
        self.x.append(x)
        self.y.append(y)
        self.sinalizador.append(sinalizador)
        self.origem.append(origem)
        self.parada.append(tuple(parada))
        self.moldes.append(list(moldes))

    def todos_os_moldes(self) -> list[Molde]:
        return [m for ms in self.moldes for m in ms]

    def matriz(self) -> np.ndarray:
        if not self.x:
            return np.zeros((0, N_QUADROS, self.n_atributos), dtype=np.float32)
        return np.stack(self.x)

    def __len__(self):
        return len(self.y)

    n_atributos: int = N_ATRIBUTOS


def carregar_divisao(path: Path | None = None) -> dict:
    d = json.loads((path or TRAINING_ROOT / "divisao.json").read_text(encoding="utf-8"))
    vistos: dict[str, str] = {}
    for grupo in ("treino", "validacao", "teste", "externo"):
        for s in d.get(grupo, []):
            if s in vistos:
                raise ValueError(f"{s} está em {vistos[s]} e em {grupo}")
            vistos[s] = grupo
    return d


def grupo_de(meta: dict, divisao: dict) -> str | None:
    if meta["origem"] == "webcam":
        if meta["sinal"] != NENHUM:
            return "webcam_sinais"
        sessao = meta["detalhe"].removeprefix("sessao-").split("-")[0]
        regras = divisao["webcam"]
        return regras["nenhum_por_sessao"].get(sessao, regras["nenhum_outras_sessoes"])
    if meta["origem"] == "synae":
        return "externo" if meta["sinalizador"] in divisao.get("externo", []) else None
    for grupo in ("treino", "validacao", "teste"):
        if meta["sinalizador"] in divisao[grupo]:
            return grupo
    return None


def ler_npz(path: Path) -> tuple[np.ndarray, np.ndarray, int, int, dict]:
    """(pontos, tempo_ms, largura, altura, meta)."""
    with np.load(path, allow_pickle=False) as z:
        return z["pontos"], z["tempo_ms"], int(z["largura"]), int(z["altura"]), json.loads(str(z["meta"]))


def rotular(meta: dict, excluir: bool = True) -> dict | None:
    """Aplica os mapas aprovados (fase 9) ao meta do .npz: a glosa do EQT pela pasta e a do Synae pelo
    nome do arquivo, e a pessoa do Synae pelo registro. None: fica de fora (vídeo na lista `excluir` do
    mapa da fonte, ou sinal do Synae que não está no treino)."""
    origem = meta["origem"]
    if excluir and origem in ("minds", "ifce", "eqt", "synae") and meta["video"] in mapa(origem).get("excluir", []):
        return None
    if origem == "eqt":
        num = meta["detalhe"].split("-", 1)[0]
        return {**meta, "sinal": mapa("eqt")["isolados"][f"{num}_{meta['sinal']}"]}
    if origem == "synae":
        m = mapa("synae")
        if meta["sinal"] not in m["sinais"]:
            return None
        registro = meta["detalhe"].split("-", 1)[0]
        return {**meta, "sinal": m["sinais"][meta["sinal"]], "sinalizador": m["pessoas"][registro]}
    return meta


def ler_rosto(path: Path) -> np.ndarray:
    """(T, 53): os 52 blendshapes (NaN sem rosto) e o indicador de rosto detectado (0 ou 1).
    Existe nos .npz desde o extrator v2 (no v3, pelo recorte da cabeça)."""
    with np.load(path, allow_pickle=False) as z:
        if "rosto" not in z.files:
            raise ValueError(f"sem rosto (extraído antes do extrator v2): {path.name}")
        rosto, detectado = z["rosto"], z["rosto_detectado"]
    if rosto.shape != (len(detectado), N_BLENDSHAPES):
        raise ValueError(f"rosto em formato inesperado: {rosto.shape}")
    return np.concatenate([rosto, detectado[:, None].astype(np.float32)], axis=1)


def ler_rosto_v2(path: Path, tempo_ms: np.ndarray) -> np.ndarray:
    """(T, 77): os atributos do rosto v2 (treino.normalizar.atributos_rosto). Precisa do extrator v4
    (blendshapes e ângulos da cabeça)."""
    with np.load(path, allow_pickle=False) as z:
        if "cabeca" not in z.files:
            raise ValueError(f"sem os ângulos da cabeça (extraído antes do extrator v4): {path.name}")
        rosto, cabeca = z["rosto"], z["cabeca"]
    return atributos_rosto(rosto, cabeca, tempo_ms)


def carregar(
    base: Path,
    arquivos: list[str],
    divisao: dict,
    repouso: bool = True,
    rosto: bool = False,
    fontes: set[str] | None = None,
    excluir: bool = True,
    rosto_versao: int = 1,
) -> dict[str, Conjunto]:
    """Lê cada arquivo do manifesto. `repouso`: também tira "nenhum sinal" dos trechos sem mãos.
    `rosto`: acrescenta os blendshapes a cada quadro (N_ATRIBUTOS + N_ATRIBUTOS_ROSTO atributos).
    `fontes`: só estas origens (o perfil de licença); a webcam e o teste externo (Synae) sempre entram.
    `excluir`: tira os vídeos da lista `excluir` dos mapas (False só para reproduzir o treino v3).
    `rosto_versao`: 1 = os 52 blendshapes crus e o indicador (53); 2 = os atributos do rosto v2 (77)."""
    if rosto_versao not in (1, 2):
        raise ValueError(f"versão do rosto desconhecida: {rosto_versao}")
    n_rosto = N_ATRIBUTOS_ROSTO if rosto_versao == 1 else N_ATRIBUTOS_ROSTO_V2
    n = N_ATRIBUTOS + (n_rosto if rosto else 0)
    conjuntos = {g: Conjunto(n_atributos=n) for g in GRUPOS}
    for rel in sorted(arquivos):
        origem = rel.split("/", 1)[0]
        if fontes is not None and origem not in fontes and origem not in ("webcam", "synae"):
            continue
        path = landmarks_dir(base) / rel
        pontos, tempo, w, h, meta = ler_npz(path)
        meta = rotular(meta, excluir)
        if meta is None:
            continue
        face = None
        if rosto:
            face = ler_rosto(path) if rosto_versao == 1 else ler_rosto_v2(path, tempo)
        grupo = grupo_de(meta, divisao)
        if grupo is None:
            raise ValueError(f"{meta['sinalizador']} não está em divisao.json ({rel})")
        conj = conjuntos[grupo]
        try:
            x = normalizar(pontos, w, h, tempo, extra=face)
        except SequenciaVazia:
            continue
        a = analisar(pontos, w, h, tempo)
        conj.add(x, meta["sinal"], meta["sinalizador"], meta["origem"], maos_paradas(a), moldes_do_video(a), meta["video"])
        if repouso and meta["origem"] not in ("webcam", "synae"):
            for trecho in trechos_sem_maos(pontos, w, h, tempo):
                seg, t = pontos[trecho], tempo[trecho]
                x = normalizar(seg, w, h, t, recortar=False, extra=None if face is None else face[trecho])
                conj.add(x, NENHUM, meta["sinalizador"], f"{meta['origem']}-repouso", maos_paradas(analisar(seg, w, h, t)))
    return conjuntos
