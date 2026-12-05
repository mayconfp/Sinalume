/**
 * Gravação de voz pelo MediaRecorder (WebM/Opus; no Safari, MP4).
 * - O microfone só é pedido dentro do clique em Gravar (iniciar() é chamado pelo botão).
 * - Na chamada, `iniciar(fonte)` grava uma cópia (clone) do microfone que a sala já publica, sem pedir
 *   de novo; parar a cópia não mexe no microfone da chamada.
 * - As tracks são paradas ao terminar, ao desmontar, com a aba oculta, no pagehide e quando a
 *   track termina sozinha (permissão revogada ou microfone desligado).
 * - O áudio só existe em memória até ser entregue a `aoTerminar`; nada vai para o armazenamento.
 */
import { useCallback, useEffect, useRef, useState } from "react";

export const MAX_SEGUNDOS = 30;
const TIPOS = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"] as const;

/**
 * Captura pensada para o reconhecimento de voz (docs/adr/007-transcricao-whisper.md):
 * - mono: o Whisper usa um canal só, e o segundo só dobraria os bytes;
 * - ganho automático: quem fala longe ou baixo do celular chega com volume útil;
 * - cancelamento de eco e de ruído do navegador continuam ligados.
 */
export const RESTRICOES_AUDIO: MediaTrackConstraints = {
  channelCount: 1,
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
};
/** 128 kbit/s: o Opus sem pedir taxa pode cair para ~32 kbit/s, e perde consoantes. 30 s dão ~480 KB. */
export const BITS_POR_SEGUNDO = 128_000;

export type EstadoGravador = "parado" | "pedindo" | "gravando";
export type ErroGravador = "microfone_bloqueado" | "sem_microfone" | "sem_suporte" | "interrompida" | "curta";

function tipoSuportado(): string {
  if (typeof MediaRecorder === "undefined") return "";
  return TIPOS.find((tipo) => MediaRecorder.isTypeSupported(tipo)) ?? "";
}

export function useGravador(aoTerminar: (audio: Blob) => void) {
  const [estado, setEstado] = useState<EstadoGravador>("parado");
  const [segundos, setSegundos] = useState(0);
  const [erro, setErro] = useState<ErroGravador | null>(null);
  const gravador = useRef<MediaRecorder | null>(null);
  const fluxo = useRef<MediaStream | null>(null);
  const relogio = useRef<number | null>(null);
  const descartar = useRef(false);
  const aoTerminarRef = useRef(aoTerminar);

  useEffect(() => {
    aoTerminarRef.current = aoTerminar;
  }, [aoTerminar]);

  const soltarMicrofone = useCallback(() => {
    if (relogio.current !== null) {
      window.clearInterval(relogio.current);
      relogio.current = null;
    }
    for (const track of fluxo.current?.getTracks() ?? []) track.stop();
    fluxo.current = null;
  }, []);

  /** Para e entrega o áudio. */
  const parar = useCallback(() => {
    const atual = gravador.current;
    if (atual && atual.state !== "inactive") atual.stop();
    else soltarMicrofone();
  }, [soltarMicrofone]);

  /** Para sem entregar nada (aba oculta, troca de tela, microfone perdido). */
  const cancelar = useCallback(
    (motivo: ErroGravador | null) => {
      descartar.current = true;
      if (motivo !== null) setErro(motivo);
      parar();
      soltarMicrofone();
      setEstado("parado");
    },
    [parar, soltarMicrofone],
  );

  const iniciar = useCallback(async (fonte?: MediaStreamTrack) => {
    if (estado !== "parado") return;
    setErro(null);
    // Fora de contexto seguro (http fora de localhost) o navegador não expõe mediaDevices.
    const dispositivos = navigator.mediaDevices as MediaDevices | undefined;
    if (typeof MediaRecorder === "undefined" || (dispositivos === undefined && fonte === undefined)) {
      setErro("sem_suporte");
      return;
    }
    setEstado("pedindo");
    let stream: MediaStream;
    try {
      if (fonte !== undefined) {
        if (fonte.kind !== "audio" || fonte.readyState !== "live") throw new DOMException("sem fonte", "NotFoundError");
        stream = new MediaStream([fonte.clone()]);
      } else if (dispositivos !== undefined) {
        stream = await dispositivos.getUserMedia({ audio: RESTRICOES_AUDIO });
      } else {
        throw new DOMException("sem suporte", "NotSupportedError");
      }
    } catch (error) {
      const nome = error instanceof DOMException ? error.name : "";
      setErro(nome === "NotFoundError" || nome === "OverconstrainedError" ? "sem_microfone" : "microfone_bloqueado");
      setEstado("parado");
      return;
    }
    fluxo.current = stream;
    descartar.current = false;
    const tipo = tipoSuportado();
    const recorder = new MediaRecorder(stream, tipo ? { mimeType: tipo, audioBitsPerSecond: BITS_POR_SEGUNDO } : { audioBitsPerSecond: BITS_POR_SEGUNDO });
    const partes: Blob[] = [];
    const inicio = Date.now();
    recorder.ondataavailable = (evento) => {
      if (evento.data.size > 0) partes.push(evento.data);
    };
    recorder.onstop = () => {
      soltarMicrofone();
      gravador.current = null;
      setEstado("parado");
      setSegundos(0);
      if (descartar.current) return;
      if (Date.now() - inicio < 500 || partes.length === 0) {
        setErro("curta");
        return;
      }
      aoTerminarRef.current(new Blob(partes, { type: recorder.mimeType || tipo || "audio/webm" }));
    };
    for (const track of stream.getAudioTracks()) {
      track.addEventListener("ended", () => {
        cancelar("interrompida");
      });
    }
    gravador.current = recorder;
    recorder.start();
    setSegundos(0);
    setEstado("gravando");
    relogio.current = window.setInterval(() => {
      const decorridos = Math.floor((Date.now() - inicio) / 1000);
      setSegundos(decorridos);
      if (decorridos >= MAX_SEGUNDOS) parar();
    }, 250);
  }, [cancelar, estado, parar, soltarMicrofone]);

  // Aba oculta ou página saindo: nada continua gravando sem a pessoa ver.
  useEffect(() => {
    const aoOcultar = () => {
      if (document.visibilityState === "hidden" && gravador.current) cancelar("interrompida");
    };
    const aoSair = () => {
      if (gravador.current) cancelar(null);
    };
    document.addEventListener("visibilitychange", aoOcultar);
    window.addEventListener("pagehide", aoSair);
    return () => {
      document.removeEventListener("visibilitychange", aoOcultar);
      window.removeEventListener("pagehide", aoSair);
    };
  }, [cancelar]);

  // Ao sair da tela: solta o microfone.
  useEffect(
    () => () => {
      descartar.current = true;
      const atual = gravador.current;
      if (atual && atual.state !== "inactive") atual.stop();
      soltarMicrofone();
    },
    [soltarMicrofone],
  );

  /** Para sem entregar o áudio e sem erro (a outra pessoa da conversa vai usar a câmera). */
  const descartarGravacao = useCallback(() => {
    if (gravador.current || fluxo.current) cancelar(null);
  }, [cancelar]);

  return { estado, segundos, erro, iniciar, parar, descartar: descartarGravacao };
}
