/**
 * Câmera → worker (MediaPipe, recorte e normalização) → API → sinal reconhecido (docs/machine-learning.md).
 * - A câmera só é pedida dentro do clique (ligar() é chamado pelo botão), sem áudio, em 640 × 480.
 *   Na chamada, `ligar(fonte)` usa uma cópia (clone) da câmera que a sala já publica, sem pedir de novo.
 * - As tracks param e o worker é encerrado ao desligar, ao desmontar (troca de rota), com a aba oculta,
 *   no pagehide e quando a track termina sozinha.
 * - Só um quadro por vez vai para o worker. Nenhum quadro é guardado; o vídeo só aparece no <video>.
 * - Os sinais reconhecidos ficam só no estado da tela.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { classificarSinal, type Classificacao } from "../api/sinais";
import { desenharPontos } from "./desenho";
import { lerDoWorker, type DoWorker, type ParaWorker } from "./mensagens";
import { criarWorker } from "./trustedWorker";

export type EstadoCamera = "desligada" | "pedindo" | "carregando" | "ligada";
export type ErroCamera = "camera_bloqueada" | "sem_camera" | "sem_suporte" | "interrompida" | "modelo" | "classificar";
export interface Deteccao {
  maos: boolean;
  corpo: boolean;
  bracos: boolean;
  rosto: boolean;
}
/** Painel de diagnóstico (temporário, até produção): quadros por segundo e o rosto analisado. */
export interface Painel {
  quadrosPorSegundo: number;
  angulos: [number, number, number] | null;
  /** Quadros e duração do último sinal recortado. */
  ultimaJanela: { quadros: number; duracaoMs: number } | null;
}

export const MAX_SINAIS = 20;
/** Abaixo disso, a janela do sinal fica com poucos quadros (o treino viu ~30 por segundo) e o resultado
 * não tem sentido: o reconhecimento pausa, com aviso, em vez de mandar sinais. Valor inicial, por medida. */
export const MIN_QUADROS_POR_SEGUNDO = 10;

export function useSinais() {
  const video = useRef<HTMLVideoElement | null>(null);
  // Pontos desenhados sobre o vídeo (temporário, até produção: docs/machine-learning.md)
  const tela = useRef<HTMLCanvasElement | null>(null);
  const [estado, setEstado] = useState<EstadoCamera>("desligada");
  const [erro, setErro] = useState<ErroCamera | null>(null);
  const [deteccao, setDeteccao] = useState<Deteccao | null>(null);
  const [aviso, setAviso] = useState<"qualidade" | "lenta" | null>(null);
  const qps = useRef<number | null>(null);
  const ultimaJanela = useRef<Painel["ultimaJanela"]>(null);
  const [sinais, setSinais] = useState<string[]>([]);
  const [ultimo, setUltimo] = useState<Classificacao | null>(null);
  const [painel, setPainel] = useState<Painel | null>(null);
  const contagem = useRef({ inicio: 0, quadros: 0 });
  const fluxo = useRef<MediaStream | null>(null);
  const worker = useRef<Worker | null>(null);
  const ocupado = useRef(false);
  const ligado = useRef(false);
  const envio = useRef<AbortController | null>(null);
  const proximoQuadro = useRef<() => void>(() => undefined);

  const desligar = useCallback((motivo: ErroCamera | null = null) => {
    ligado.current = false;
    for (const track of fluxo.current?.getTracks() ?? []) track.stop();
    fluxo.current = null;
    if (video.current) video.current.srcObject = null;
    const c = tela.current;
    c?.getContext("2d")?.clearRect(0, 0, c.width, c.height);
    const w = worker.current;
    if (w) {
      const parar: ParaWorker = { tipo: "parar" };
      w.postMessage(parar);
      w.terminate();
    }
    worker.current = null;
    ocupado.current = false;
    envio.current?.abort();
    envio.current = null;
    setDeteccao(null);
    setPainel(null);
    contagem.current = { inicio: 0, quadros: 0 };
    qps.current = null;
    ultimaJanela.current = null;
    setEstado("desligada");
    if (motivo !== null) setErro(motivo);
  }, []);

  // Laço dos quadros: um por vez, no ritmo do vídeo.
  useEffect(() => {
    const agendar = (v: HTMLVideoElement) => {
      if (!ligado.current) return;
      if ("requestVideoFrameCallback" in v) {
        v.requestVideoFrameCallback(() => {
          proximoQuadro.current();
        });
      } else {
        window.setTimeout(() => {
          proximoQuadro.current();
        }, 33);
      }
    };
    proximoQuadro.current = () => {
      const v = video.current;
      const w = worker.current;
      if (!ligado.current || v === null || w === null) return;
      if (ocupado.current || v.readyState < 2 || v.videoWidth === 0) {
        agendar(v);
        return;
      }
      ocupado.current = true;
      createImageBitmap(v).then(
        (imagem) => {
          if (!ligado.current || worker.current !== w) {
            imagem.close();
            return;
          }
          const quadro: ParaWorker = { tipo: "quadro", imagem, tMs: performance.now() };
          w.postMessage(quadro, [imagem]);
          agendar(v);
        },
        () => {
          ocupado.current = false;
          agendar(v);
        },
      );
    };
  }, []);

  const classificar = useCallback((tensor: Float32Array) => {
    envio.current?.abort();
    const controle = new AbortController();
    envio.current = controle;
    classificarSinal(tensor, controle.signal).then(
      (resultado) => {
        setUltimo(resultado);
        const sinal = resultado.sinal;
        if (sinal !== null) setSinais((atuais) => [...atuais, sinal].slice(-MAX_SINAIS));
      },
      () => {
        if (!controle.signal.aborted) setErro("classificar");
      },
    );
  }, []);

  const aoMensagem = useCallback(
    (mensagem: DoWorker) => {
      switch (mensagem.tipo) {
        case "pronto":
          setEstado("ligada");
          proximoQuadro.current();
          break;
        case "erro":
          if (mensagem.motivo === "quadro") ocupado.current = false;
          else desligar("modelo");
          break;
        case "processado": {
          ocupado.current = false;
          const c = tela.current;
          const v = video.current;
          if (c !== null && v !== null && v.videoWidth > 0) {
            if (c.width !== v.videoWidth) c.width = v.videoWidth;
            if (c.height !== v.videoHeight) c.height = v.videoHeight;
            const pincel = c.getContext("2d");
            if (pincel !== null) desenharPontos(pincel, mensagem.pontos, c.width, c.height, mensagem.recorte);
          }
          // O painel é atualizado no máximo duas vezes por segundo, não a cada quadro
          const agora = performance.now();
          const cont = contagem.current;
          if (cont.inicio === 0) cont.inicio = agora;
          cont.quadros++;
          if (agora - cont.inicio >= 500) {
            const [g = Number.NaN, a = Number.NaN, r = Number.NaN] = mensagem.cabeca;
            const medido = (cont.quadros * 1000) / (agora - cont.inicio);
            qps.current = medido;
            setAviso((atual) => (medido < MIN_QUADROS_POR_SEGUNDO ? "lenta" : atual === "lenta" ? null : atual));
            setPainel({
              quadrosPorSegundo: medido,
              angulos: mensagem.rosto && ![g, a, r].some(Number.isNaN) ? [g, a, r] : null,
              ultimaJanela: ultimaJanela.current,
            });
            contagem.current = { inicio: agora, quadros: 0 };
          }
          // Só redesenha a tela quando a detecção muda (não a cada quadro)
          setDeteccao((atual) =>
            atual?.maos === mensagem.maos &&
            atual.corpo === mensagem.corpo &&
            atual.bracos === mensagem.bracos &&
            atual.rosto === mensagem.rosto
              ? atual
              : { maos: mensagem.maos, corpo: mensagem.corpo, bracos: mensagem.bracos, rosto: mensagem.rosto },
          );
          break;
        }
        case "sinal":
          ultimaJanela.current = { quadros: mensagem.quadros, duracaoMs: mensagem.duracaoMs };
          // Máquina lenta: a janela não tem quadros suficientes para o modelo; nada é enviado
          if (qps.current === null || qps.current < MIN_QUADROS_POR_SEGUNDO) break;
          setAviso(null);
          classificar(mensagem.tensor);
          break;
        case "descartado":
          if (mensagem.motivo === "qualidade") setAviso("qualidade");
          break;
      }
    },
    [classificar, desligar],
  );

  const ligar = useCallback(async (fonte?: MediaStreamTrack) => {
    if (estado !== "desligada") return;
    setErro(null);
    setAviso(null);
    const dispositivos = navigator.mediaDevices as MediaDevices | undefined;
    if (
      (dispositivos === undefined && fonte === undefined) ||
      typeof Worker === "undefined" ||
      typeof createImageBitmap === "undefined"
    ) {
      setErro("sem_suporte");
      return;
    }
    setEstado("pedindo");
    let stream: MediaStream;
    try {
      if (fonte !== undefined) {
        if (fonte.kind !== "video" || fonte.readyState !== "live") throw new DOMException("sem fonte", "NotFoundError");
        stream = new MediaStream([fonte.clone()]);
      } else if (dispositivos !== undefined) {
        stream = await dispositivos.getUserMedia({ audio: false, video: { width: 640, height: 480, facingMode: "user" } });
      } else {
        throw new DOMException("sem suporte", "NotSupportedError");
      }
    } catch (error) {
      const nome = error instanceof DOMException ? error.name : "";
      setErro(nome === "NotFoundError" || nome === "OverconstrainedError" ? "sem_camera" : "camera_bloqueada");
      setEstado("desligada");
      return;
    }
    fluxo.current = stream;
    ligado.current = true;
    for (const track of stream.getVideoTracks()) {
      track.addEventListener("ended", () => {
        desligar("interrompida");
      });
    }
    const v = video.current;
    if (v) {
      v.srcObject = stream;
      v.play().catch(() => undefined);
    }
    setEstado("carregando");
    const w = criarWorker();
    worker.current = w;
    w.addEventListener("message", (evento: MessageEvent<unknown>) => {
      if (worker.current !== w) return;
      const mensagem = lerDoWorker(evento.data);
      if (mensagem !== null) aoMensagem(mensagem); // formato desconhecido: ignorado
    });
    w.addEventListener("error", () => {
      desligar("modelo");
    });
    const iniciar: ParaWorker = { tipo: "iniciar" };
    w.postMessage(iniciar);
  }, [aoMensagem, desligar, estado]);

  // Aba oculta ou página saindo: a câmera não continua ligada sem a pessoa ver.
  useEffect(() => {
    const aoOcultar = () => {
      if (document.visibilityState === "hidden" && ligado.current) desligar("interrompida");
    };
    const aoSair = () => {
      if (ligado.current) desligar(null);
    };
    document.addEventListener("visibilitychange", aoOcultar);
    window.addEventListener("pagehide", aoSair);
    return () => {
      document.removeEventListener("visibilitychange", aoOcultar);
      window.removeEventListener("pagehide", aoSair);
    };
  }, [desligar]);

  // Ao sair da tela: solta a câmera e encerra o worker.
  useEffect(
    () => () => {
      desligar(null);
    },
    [desligar],
  );

  const limpar = useCallback(() => {
    setSinais([]);
    setUltimo(null);
  }, []);

  const desligarAgora = useCallback(() => {
    desligar(null);
  }, [desligar]);

  return { video, tela, estado, erro, deteccao, aviso, sinais, ultimo, painel, ligar, desligar: desligarAgora, limpar };
}
