/**
 * Câmera → worker (MediaPipe, recorte, normalização e classificação no aparelho) → sinal reconhecido
 * (docs/machine-learning.md). Sem os pesos no aparelho, o tensor vai à API, como antes.
 * Com o aparelho lento, o worker passa a extração para o servidor (docs/balanceamento.md), se a pessoa não
 * desligou "Usar o servidor quando o aparelho estiver lento" (ligado por padrão, só na memória desta tela).
 * - A câmera só é pedida dentro do clique (ligar() é chamado pelo botão), sem áudio, em 640 × 480.
 *   Na chamada, `ligar(fonte)` usa uma cópia (clone) da câmera que a sala já publica, sem pedir de novo.
 * - As tracks param e o worker é encerrado ao desligar, ao desmontar (troca de rota), com a aba oculta,
 *   no pagehide e quando a track termina sozinha.
 * - O próximo quadro só vai para o worker quando ele avisa "livre". Nenhum quadro é guardado; o vídeo só
 *   aparece no <video>.
 * - Os sinais reconhecidos ficam só no estado da tela.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { readCsrfToken, refreshSession } from "../api/client";
import { classificarSinal, pesosDaMemoria, type Classificacao } from "../api/sinais";
import type { Lado } from "./balanceador";
import { desenharPontos } from "./desenho";
import { lerDoWorker, type Delegado, type DoWorker, type ParaWorker } from "./mensagens";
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
  /** Quadros por segundo que a câmera entrega (com pouca luz, o celular baixa a taxa sozinho). */
  cameraPorSegundo: number;
  angulos: [number, number, number] | null;
  /** Quadros e duração do último sinal recortado. */
  ultimaJanela: { quadros: number; duracaoMs: number } | null;
  /** Onde o MediaPipe roda (docs/machine-learning.md). */
  delegado: Delegado | null;
  /** Média do tempo de cada modelo por quadro, em ms (null sem medida; rosto null quando não rodou). */
  tempos: { maos: number; corpo: number; rosto: number | null } | null;
  /** Onde o sinal é classificado (docs/machine-learning.md) e o tempo da última classificação no aparelho. */
  classificacao: Lado;
  msClassificar: number | null;
  /** Onde os pontos são extraídos (docs/balanceamento.md) e a ida e volta recente ao servidor, em ms. */
  extracao: Lado;
  idaEVoltaMs: number | null;
  preparoMs: number | null;
}

export const MAX_SINAIS = 20;
/** Abaixo disso, a janela do sinal fica com poucos quadros e o reconhecimento pausa, com aviso, em vez de
 * mandar sinais. Medido (2026-12-05, docs/machine-learning.md): o modelo em produção, no teste com os vídeos
 * reamostrados, acerta 88,6% a 30 quadros por segundo, 87,1% a 10, 86,3% a 7,6 e 87,8% a 6,1. O 10 inicial
 * (sem medida) descartava sinais do celular a 9 e do notebook a 7,6; 6 é o menor valor medido. */
export const MIN_QUADROS_POR_SEGUNDO = 6;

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
  const contagem = useRef({ inicio: 0, quadros: 0, maos: 0, corpo: 0, rosto: 0, quadrosRosto: 0 });
  const delegado = useRef<Delegado | null>(null);
  // Um sinal recortado foi descartado porque o aparelho está lento (a tela diz isso, em vez de silêncio)
  const [ignorado, setIgnorado] = useState(false);
  // Palpite durante o sinal: provisório, só nesta tela (não vai para a frase nem para a chamada)
  const [palpite, setPalpite] = useState<string | null>(null);
  const classificacao = useRef<Painel["classificacao"]>("servidor");
  const msClassificar = useRef<number | null>(null);
  // Balanceamento: onde a extração roda (só no painel de diagnóstico) e a escolha da pessoa.
  const extracaoRef = useRef<Lado>("aparelho");
  const idaEVolta = useRef<number | null>(null);
  const preparo = useRef<number | null>(null);
  const [usarServidor, setUsarServidorEstado] = useState(true);
  const usarServidorRef = useRef(true);
  const pesos = useRef<AbortController | null>(null);
  const fluxo = useRef<MediaStream | null>(null);
  const worker = useRef<Worker | null>(null);
  const ocupado = useRef(false);
  const ligado = useRef(false);
  const envio = useRef<AbortController | null>(null);
  const proximoQuadro = useRef<() => void>(() => undefined);
  const quadrosCamera = useRef(0);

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
    pesos.current?.abort();
    pesos.current = null;
    classificacao.current = "servidor";
    msClassificar.current = null;
    extracaoRef.current = "aparelho";
    idaEVolta.current = null;
    preparo.current = null;
    setPalpite(null);
    setDeteccao(null);
    setPainel(null);
    contagem.current = { inicio: 0, quadros: 0, maos: 0, corpo: 0, rosto: 0, quadrosRosto: 0 };
    delegado.current = null;
    setIgnorado(false);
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
      quadrosCamera.current++; // um aviso por quadro novo do vídeo (com requestVideoFrameCallback)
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

  const aplicar = useCallback((resultado: Classificacao) => {
    setUltimo(resultado);
    setIgnorado(false);
    const sinal = resultado.sinal;
    if (sinal !== null) setSinais((atuais) => [...atuais, sinal].slice(-MAX_SINAIS));
  }, []);

  const classificar = useCallback(
    (tensor: Float32Array) => {
      envio.current?.abort();
      const controle = new AbortController();
      envio.current = controle;
      classificarSinal(tensor, controle.signal).then(aplicar, () => {
        if (!controle.signal.aborted) setErro("classificar");
      });
    },
    [aplicar],
  );

  /** Pesos para classificar no aparelho (baixados uma vez por sessão e guardados só na memória da página).
   * Se não vierem (404, rede), os sinais seguem para o servidor. */
  const carregarPesos = useCallback(() => {
    const controle = new AbortController();
    pesos.current = controle;
    pesosDaMemoria().then(
      (dados) => {
        const w = worker.current;
        if (controle.signal.aborted || w === null) return;
        const mensagem: ParaWorker = { tipo: "pesos", dados };
        w.postMessage(mensagem, [dados]);
      },
      () => undefined,
    );
  }, []);

  /** Máquina lenta: a janela não tem quadros suficientes para o modelo; o sinal é ignorado, com aviso. */
  const lentaDemais = () => qps.current === null || qps.current < MIN_QUADROS_POR_SEGUNDO;

  const aoMensagem = useCallback(
    (mensagem: DoWorker) => {
      switch (mensagem.tipo) {
        case "pronto": {
          // Um segundo "pronto" vem quando a GPU falhou e o worker voltou para a CPU: o laço já roda.
          const primeiro = delegado.current === null;
          delegado.current = mensagem.delegado;
          setEstado("ligada");
          if (primeiro) {
            proximoQuadro.current();
            carregarPesos();
          }
          break;
        }
        case "classificador":
          classificacao.current = mensagem.pronto ? "aparelho" : "servidor";
          break;
        case "erro":
          desligar("modelo");
          break;
        case "livre":
          ocupado.current = false;
          break;
        case "modo":
          classificacao.current = mensagem.classificacao;
          idaEVolta.current = mensagem.idaEVoltaMs;
          preparo.current = mensagem.preparoMs;
          extracaoRef.current = mensagem.extracao;
          break;
        case "renovar": {
          // O canal do servidor recusou a sessão (o acesso expirou): renova pelo cliente da API e avisa.
          const w = worker.current;
          refreshSession(readCsrfToken()).then(
            (ok) => {
              if (worker.current !== w || w === null) return;
              const resposta: ParaWorker = { tipo: "renovado", ok };
              w.postMessage(resposta);
            },
            () => {
              if (worker.current !== w || w === null) return;
              const resposta: ParaWorker = { tipo: "renovado", ok: false };
              w.postMessage(resposta);
            },
          );
          break;
        }
        case "processado": {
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
          if (cont.inicio === 0) {
            cont.inicio = agora;
            quadrosCamera.current = 0;
          }
          cont.quadros++;
          const [tMaos = 0, tCorpo = 0, tRosto = Number.NaN] = mensagem.tempos;
          cont.maos += tMaos;
          cont.corpo += tCorpo;
          if (!Number.isNaN(tRosto)) {
            cont.rosto += tRosto;
            cont.quadrosRosto++;
          }
          if (agora - cont.inicio >= 500) {
            const [g = Number.NaN, a = Number.NaN, r = Number.NaN] = mensagem.cabeca;
            const medido = (cont.quadros * 1000) / (agora - cont.inicio);
            const camera = (quadrosCamera.current * 1000) / (agora - cont.inicio);
            quadrosCamera.current = 0;
            qps.current = medido;
            setAviso((atual) => (medido < MIN_QUADROS_POR_SEGUNDO ? "lenta" : atual === "lenta" ? null : atual));
            setPainel({
              quadrosPorSegundo: medido,
              cameraPorSegundo: camera,
              angulos: mensagem.rosto && ![g, a, r].some(Number.isNaN) ? [g, a, r] : null,
              ultimaJanela: ultimaJanela.current,
              delegado: delegado.current,
              tempos: {
                maos: cont.maos / cont.quadros,
                corpo: cont.corpo / cont.quadros,
                rosto: cont.quadrosRosto > 0 ? cont.rosto / cont.quadrosRosto : null,
              },
              classificacao: classificacao.current,
              msClassificar: msClassificar.current,
              extracao: extracaoRef.current,
              idaEVoltaMs: idaEVolta.current,
              preparoMs: preparo.current,
            });
            contagem.current = { inicio: agora, quadros: 0, maos: 0, corpo: 0, rosto: 0, quadrosRosto: 0 };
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
          setPalpite(null);
          if (lentaDemais()) {
            setIgnorado(true); // nada é enviado
            break;
          }
          setAviso(null);
          classificar(mensagem.tensor);
          break;
        case "classificado":
          ultimaJanela.current = { quadros: mensagem.quadros, duracaoMs: mensagem.duracaoMs };
          msClassificar.current = mensagem.ms;
          setPalpite(null);
          if (lentaDemais()) {
            setIgnorado(true);
            break;
          }
          setAviso(null);
          aplicar({ sinal: mensagem.sinal, candidatos: mensagem.candidatos });
          break;
        case "palpite":
          setPalpite(mensagem.sinal);
          break;
        case "descartado":
          setPalpite(null);
          if (mensagem.motivo === "qualidade") setAviso("qualidade");
          break;
      }
    },
    [aplicar, carregarPesos, classificar, desligar],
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
        stream = await dispositivos.getUserMedia({ audio: false, video: { width: 640, height: 480, facingMode: "user", frameRate: { ideal: 30 } } });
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
    const servidor: ParaWorker = { tipo: "servidor", usar: usarServidorRef.current };
    w.postMessage(servidor);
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
    setIgnorado(false);
    setPalpite(null);
  }, []);

  const desligarAgora = useCallback(() => {
    desligar(null);
  }, [desligar]);

  /** "Usar o servidor quando o aparelho estiver lento": vale na hora, inclusive com a câmera ligada. */
  const setUsarServidor = useCallback((usar: boolean) => {
    usarServidorRef.current = usar;
    setUsarServidorEstado(usar);
    const w = worker.current;
    if (w !== null) {
      const mensagem: ParaWorker = { tipo: "servidor", usar };
      w.postMessage(mensagem);
    }
  }, []);

  return {
    video,
    tela,
    estado,
    erro,
    deteccao,
    aviso,
    ignorado,
    palpite,
    sinais,
    ultimo,
    painel,
    usarServidor,
    setUsarServidor,
    ligar,
    desligar: desligarAgora,
    limpar,
  };
}
