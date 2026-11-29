"""Gravação pela webcam, só em landmarks: o vídeo fica na memória e nunca vai para o disco.

Serve para (1) avaliar o modelo numa câmera comum e (2) gravar a classe "nenhum sinal" (mãos
paradas, mãos fora do quadro e gestos comuns que não são sinais).

Uso:
  python -m treino.webcam --listar
  python -m treino.webcam --sessao 1 --nenhum --tomadas 20
  python -m treino.webcam --sessao 1 --sinais AMOR,AZUL --tomadas 3
"""

import argparse
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import numpy as np

from treino import manifesto
from treino.config import data_dir, landmarks_dir
from treino.extrair import destino, salvar
from treino.landmarks import Extrator, baixar_modelos, extrair
from treino.rotulos import NENHUM, Amostra, mapa

PESSOA = "webcam-01"
CONSENTIMENTO = "consentimento.json"
TEXTO_CONSENTIMENTO = (
    "Vou gravar pela webcam. O vídeo fica só na memória e é descartado; ficam salvos apenas os "
    "landmarks: os pontos das mãos e do corpo e a minha expressão facial, guardada como 52 números "
    "de expressão (blendshapes) por quadro, sem a malha do rosto e sem imagem do rosto. Eles ficam em "
    "{pasta}, fora do repositório, para treinar e avaliar o classificador de sinais do Sinalume. "
    "Posso apagar esses dados a qualquer momento apagando a pasta."
)


def listar_dispositivos() -> list[str]:
    import av
    import av.logging

    av.logging.set_level(av.logging.VERBOSE)
    with av.logging.Capture() as logs:
        try:
            av.open("video=dummy", format="dshow", options={"list_devices": "true"})
        except av.error.ExitError:
            pass
    av.logging.set_level(None)
    texto = "".join(msg for _, origem, msg in logs if origem == "dshow")
    return [linha.split('"')[1] for linha in texto.splitlines() if linha.startswith('"') and "(video)" in linha]


def sinais_conhecidos() -> list[str]:
    minds = [glosa for _, glosa in mapa("minds")["sinais"].values()]
    return sorted(set(minds) | set(mapa("ifce")["sinais"].values()))


def garantir_consentimento(pasta: Path, perguntar: Callable[[str], str] = input) -> None:
    arquivo = pasta / CONSENTIMENTO
    if arquivo.exists():
        return
    print(TEXTO_CONSENTIMENTO.format(pasta=pasta))
    if perguntar('Digite "sim" para consentir: ').strip().lower() != "sim":
        raise SystemExit("sem consentimento: nada foi gravado")
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(
        json.dumps(
            {
                "pessoa": PESSOA,
                "data": datetime.now().isoformat(timespec="seconds"),
                "texto": TEXTO_CONSENTIMENTO.format(pasta=pasta),
                "dados_salvos": "somente landmarks das mãos e do corpo e blendshapes do rosto",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def capturar(dispositivo: str, segundos: float, abrir=None) -> list[tuple[np.ndarray, int]]:
    """Quadros RGB em memória durante `segundos`. Nada é escrito em disco."""
    if abrir is None:
        import av

        def abrir(nome):
            return av.open(f"video={nome}", format="dshow", options={"framerate": "30"})

    from treino.landmarks import preparar_quadro

    quadros, inicio = [], None
    with abrir(dispositivo) as container:
        for frame in container.decode(video=0):
            agora = time.monotonic()
            inicio = inicio if inicio is not None else agora
            if agora - inicio > segundos:
                break
            quadros.append((preparar_quadro(frame), int((agora - inicio) * 1000)))
    return quadros


def contagem(texto: str, segundos: int = 3) -> None:
    for i in range(segundos, 0, -1):
        print(f"\r{texto} em {i}...   ", end="", flush=True)
        time.sleep(1)
    print(f"\r{texto}: GRAVANDO          ", flush=True)


def gravar(
    base: Path,
    sessao: int,
    rotulos: list[str],
    tomadas: int,
    segundos: float,
    dispositivo: str,
    capturar_fn=capturar,
    extrator_fn=None,
    pausa: Callable[[str], None] = contagem,
) -> list[Path]:
    feitos = set(manifesto.ler(base))
    extrator_fn = extrator_fn or (lambda: Extrator(baixar_modelos(base / "modelos" / "mediapipe")))
    salvos = []
    for rotulo in rotulos:
        for k in range(1, tomadas + 1):
            amostra = Amostra("webcam", rotulo, PESSOA, f"sessao-{sessao}-{rotulo.lower()}-{k:02d}")
            dest = destino(base, amostra)
            while dest.relative_to(landmarks_dir(base)).as_posix() in feitos:  # nunca sobrescreve
                k += 100
                amostra = Amostra("webcam", rotulo, PESSOA, f"sessao-{sessao}-{rotulo.lower()}-{k:02d}")
                dest = destino(base, amostra)
            nome = "nenhum sinal (mãos paradas ou gestos do dia a dia)" if rotulo == NENHUM else rotulo
            pausa(f"[{k}/{tomadas}] {nome}")
            quadros = capturar_fn(dispositivo, segundos)
            with extrator_fn() as ex:
                seq = extrair(quadros, ex)
            del quadros  # o vídeo só existiu na memória
            salvar(dest, seq, amostra, video="webcam (não gravado)")
            manifesto.registrar(base, dest)
            feitos.add(dest.relative_to(landmarks_dir(base)).as_posix())
            salvos.append(dest)
    return salvos


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m treino.webcam")
    parser.add_argument("--listar", action="store_true", help="lista câmeras e sinais conhecidos")
    parser.add_argument("--sessao", type=int)
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument("--nenhum", action="store_true", help='grava "nenhum sinal"')
    grupo.add_argument("--sinais", help="glosas separadas por vírgula (ex.: AMOR,AZUL)")
    parser.add_argument("--tomadas", type=int, default=3)
    parser.add_argument("--segundos", type=float, default=3.0)
    parser.add_argument("--dispositivo", default=None)
    args = parser.parse_args(argv)

    if args.listar:
        print("câmeras:", ", ".join(listar_dispositivos()) or "nenhuma")
        print("sinais:", ", ".join(sinais_conhecidos()))
        return 0
    if args.sessao is None or not (args.nenhum or args.sinais):
        parser.error("informe --sessao e --nenhum ou --sinais")
    rotulos = [NENHUM] if args.nenhum else [s.strip().upper() for s in args.sinais.split(",") if s.strip()]
    desconhecidos = set(rotulos) - set(sinais_conhecidos()) - {NENHUM}
    if desconhecidos:
        parser.error(f"sinais fora do vocabulário: {', '.join(sorted(desconhecidos))}")
    dispositivo = args.dispositivo or next(iter(listar_dispositivos()), None)
    if not dispositivo:
        parser.error("nenhuma câmera encontrada")
    base = data_dir()
    garantir_consentimento(landmarks_dir(base) / "webcam")
    salvos = gravar(base, args.sessao, rotulos, args.tomadas, args.segundos, dispositivo)
    print(f"{len(salvos)} gravações salvas (só landmarks)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
