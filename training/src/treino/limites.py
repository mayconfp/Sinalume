"""Escolha dos limites do repouso (normalização v3) e do tremor do aumento, pela distribuição dos dados.

Usa só os sinalizadores do grupo "treino" do divisao.json, nunca validação nem teste, e não olha a
acurácia de nenhum modelo. Imprime a tabela que vai para docs/machine-learning.md.

Uso: python -m treino.limites
"""

import collections
import sys
from dataclasses import dataclass, field

import numpy as np

from treino import manifesto
from treino.config import data_dir, landmarks_dir
from treino.dados import carregar_divisao, ler_npz
from treino.landmarks import MAO_DIR, MAO_ESQ
from treino.normalizar import analisar

QUADROS_INICIO = 12
"""Um vídeo "começa sem mão" quando não há mão nenhuma nos primeiros 12 quadros."""
FRACAO_SEM_MAO = 0.5
"""Sinalizador que tira as mãos do quadro: pelo menos metade dos vídeos começa sem mão."""
ALTURA_DESCANSO = 1.0
"""Mão que descansa: só os clipes em que ela fica mais de 1,0 largura de ombro abaixo dos ombros o
clipe inteiro, sem participar do sinal."""
MIN_QUADROS_CLIPE = 5
PERDA_MAXIMA = 0.10
"""Nenhum sinal pode perder mais que isso dos quadros com mão."""
GRADE_ALTURA = np.round(np.arange(0.80, 1.61, 0.05), 2)


@dataclass
class Video:
    sinalizador: str
    origem: str
    sinal: str
    altura: np.ndarray  # (T, 2)
    vel: np.ndarray  # (T, 2)
    coords: np.ndarray | None  # (T, 49, 2) nas unidades da normalização
    comeca_sem_mao: bool


@dataclass
class Grupos:
    sinalizam: list[str] = field(default_factory=list)
    descansam: dict[str, int] = field(default_factory=dict)
    """Sinalizador → mão que descansa (0 esquerda, 1 direita)."""
    fora: list[str] = field(default_factory=list)


def ler_videos(base, arquivos, treino: set[str]) -> list[Video]:
    out = []
    for rel in sorted(arquivos):
        pontos, tempo, w, h, meta = ler_npz(landmarks_dir(base) / rel)
        if meta["sinalizador"] not in treino or meta["origem"] == "webcam":
            continue
        a = analisar(pontos, w, h, tempo)
        maos = ~np.isnan(a.altura[:QUADROS_INICIO]).all(axis=1)
        out.append(
            Video(meta["sinalizador"], meta["origem"], meta["sinal"], a.altura, a.vel, a.coordenadas(), not maos.any())
        )
    return out


def mao_que_menos_se_move(videos: list[Video]) -> int:
    p75 = []
    for i in (0, 1):
        v = np.concatenate([x.vel[:, i] for x in videos])
        v = v[~np.isnan(v)]
        p75.append(np.percentile(v, 75) if len(v) else np.inf)
    return int(np.argmin(p75))


def formar_grupos(videos: list[Video]) -> Grupos:
    por = collections.defaultdict(list)
    for v in videos:
        por[v.sinalizador].append(v)
    g = Grupos()
    for s, vs in sorted(por.items()):
        sem_mao = np.mean([v.comeca_sem_mao for v in vs])
        if vs[0].origem == "minds" and sem_mao >= FRACAO_SEM_MAO:
            g.sinalizam.append(s)
        elif vs[0].origem == "ifce" or (vs[0].origem == "minds" and sem_mao == 0):
            g.descansam[s] = mao_que_menos_se_move(vs)
        else:
            g.fora.append(s)
    return g


def _descanso(videos: list[Video], g: Grupos):
    """Clipes em que a mão que descansa fica mais de ALTURA_DESCANSO abaixo dos ombros o clipe
    inteiro (sempre que detectada), sem participar do sinal. Para cada um: (vídeo, velocidades,
    tremores)."""
    for v in videos:
        if v.sinalizador not in g.descansam or v.coords is None:
            continue
        i = g.descansam[v.sinalizador]
        tem = ~np.isnan(v.altura[:, i])
        if tem.sum() < MIN_QUADROS_CLIPE or not (v.altura[tem, i] > ALTURA_DESCANSO).all():
            continue
        vel = v.vel[tem, i]
        pulso = v.coords[tem, (MAO_ESQ, MAO_DIR)[i].start]
        tremor = np.linalg.norm(pulso - np.median(pulso, axis=0), axis=1)
        yield v, vel[~np.isnan(vel)], tremor


def _se_move(vel: np.ndarray, lim_vel: float) -> bool:
    """A mão está sinalizando no clipe: o percentil 75 da velocidade dela passa do limite."""
    v = vel[~np.isnan(vel)]
    return bool(len(v)) and float(np.percentile(v, 75)) > lim_vel


def escolher(videos: list[Video], g: Grupos) -> dict:
    vels, tremores, clipes = [], [], collections.Counter()
    for v, vel, tremor in _descanso(videos, g):
        vels.append(vel)
        tremores.append(tremor)
        clipes[v.sinalizador] += 1
    lim_vel = float(np.percentile(np.concatenate(vels), 95))
    tremor_p95 = float(np.percentile(np.concatenate(tremores), 95))

    sinais = [v for v in videos if v.sinalizador in g.sinalizam]
    perdas = {}
    for lim in GRADE_ALTURA:
        por_sinal = collections.defaultdict(lambda: [0, 0])
        for v in sinais:
            for i in (0, 1):  # só a mão que se move no clipe: a parada visível é o repouso a tirar
                if not _se_move(v.vel[:, i], lim_vel):
                    continue
                tem = ~np.isnan(v.altura[:, i])
                perdido = tem & (v.altura[:, i] > lim) & (v.vel[:, i] < lim_vel)
                por_sinal[v.sinal][0] += int(perdido.sum())
                por_sinal[v.sinal][1] += int(tem.sum())
        perdas[float(lim)] = max(((p / max(t, 1)), s) for s, (p, t) in por_sinal.items())
    lim_alt = next(lim for lim in sorted(perdas) if perdas[lim][0] <= PERDA_MAXIMA)
    return {"altura": lim_alt, "velocidade": lim_vel, "tremor_p95": tremor_p95, "perdas": perdas, "clipes": clipes}


def captura(videos: list[Video], g: Grupos, lim_alt: float, lim_vel: float) -> dict[str, float]:
    """Fração dos quadros de descanso (mão que descansa, mais de 1,0 abaixo) pegos pela regra."""
    out = {}
    por = collections.defaultdict(lambda: [0, 0])
    for v in videos:
        if v.sinalizador not in g.descansam:
            continue
        i = g.descansam[v.sinalizador]
        m = v.altura[:, i] > ALTURA_DESCANSO
        pego = m & (v.altura[:, i] > lim_alt) & (v.vel[:, i] < lim_vel)
        por[v.sinalizador][0] += int(pego.sum())
        por[v.sinalizador][1] += int(m.sum())
    for s, (p, t) in sorted(por.items()):
        out[s] = p / max(t, 1)
    return out


def fmt(v: float) -> str:
    return f"{v:.2f}".replace(".", ",")


def main(argv: list[str]) -> int:
    base = data_dir()
    divisao = carregar_divisao()
    videos = ler_videos(base, list(manifesto.conferir(base)), set(divisao["treino"]))
    g = formar_grupos(videos)
    r = escolher(videos, g)
    lados = ("esquerda", "direita")
    print("## Grupos (só sinalizadores do treino)\n")
    print("| grupo | sinalizadores |\n| --- | --- |")
    print(f"| mãos que sinalizam | {', '.join(g.sinalizam)} |")
    print(f"| mãos que descansam | {', '.join(f'{s} ({lados[i]})' for s, i in g.descansam.items())} |")
    print(f"| fora dos dois | {', '.join(g.fora) or '-'} |\n")
    print("Clipes de descanso usados: " + ", ".join(f"{s} {n}" for s, n in sorted(r["clipes"].items())) + "\n")
    print(f"- LIMITE_VELOCIDADE (p95 das mãos que descansam): {fmt(r['velocidade'])} larguras de ombro/s")
    print(f"- Tremor das mãos que descansam, p95: {fmt(r['tremor_p95'])} larguras de ombro")
    print(f"- LIMITE_ALTURA (menor com perda de até {PERDA_MAXIMA:.0%} em todo sinal): {fmt(r['altura'])}\n")
    print("Perda: quadros com mão tirados, contados só na mão que se move no clipe.\n")
    print("| altura | sinal que mais perde | perda |\n| --- | --- | --- |")
    for lim, (p, s) in sorted(r["perdas"].items()):
        print(f"| {fmt(lim)} | {s} | {fmt(100 * p)}% |")
    print("\n| sinalizador | quadros da mão que descansa, abaixo de 1,0, pegos pela regra |\n| --- | --- |")
    for s, f in captura(videos, g, r["altura"], r["velocidade"]).items():
        print(f"| {s} | {100 * f:.0f}% |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
