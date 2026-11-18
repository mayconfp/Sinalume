import { useCallback, useEffect, useRef, useState, type RefObject } from "react";

import { enviarGlosa, lerMensagemDoPlayer } from "./bridge";

export interface EstadoPlayer {
  pronto: boolean;
  /** Sinalizando agora (o fim confiável é "estado" com tocando=false depois de ter tocado). */
  tocando: boolean;
  progresso: { atual: number; total: number } | null;
  erro: string | null;
}

const INICIAL: EstadoPlayer = { pronto: false, tocando: false, progresso: null, erro: null };

export function usePlayer(iframe: RefObject<HTMLIFrameElement | null>, playerOrigin: string | null) {
  const [estado, setEstado] = useState<EstadoPlayer>(INICIAL);
  const pendente = useRef<readonly string[] | null>(null);
  const prontoRef = useRef(false);

  useEffect(() => {
    if (playerOrigin === null) return undefined;
    const aoReceber = (evento: MessageEvent<unknown>) => {
      const mensagem = lerMensagemDoPlayer(evento, playerOrigin, iframe.current?.contentWindow);
      if (mensagem === null) return;
      switch (mensagem.tipo) {
        case "pronto": {
          prontoRef.current = true;
          setEstado((atual) => ({ ...atual, pronto: true }));
          const janela = iframe.current?.contentWindow;
          if (pendente.current !== null && janela) {
            enviarGlosa(janela, playerOrigin, pendente.current);
            pendente.current = null;
          }
          break;
        }
        case "estado":
          setEstado((atual) => ({ ...atual, tocando: mensagem.tocando, ...(mensagem.tocando ? {} : { progresso: null }) }));
          break;
        case "progresso":
          setEstado((atual) => ({ ...atual, progresso: { atual: mensagem.atual, total: mensagem.total } }));
          break;
        case "erro":
          setEstado((atual) => ({ ...atual, erro: mensagem.codigo }));
          break;
      }
    };
    window.addEventListener("message", aoReceber);
    return () => {
      window.removeEventListener("message", aoReceber);
    };
  }, [iframe, playerOrigin]);

  /** Manda a glosa; se o avatar ainda está carregando, guarda (só em memória) e manda quando ficar pronto. */
  const sinalizar = useCallback(
    (tokens: readonly string[]): boolean => {
      const janela = iframe.current?.contentWindow;
      if (playerOrigin === null || !janela) return false;
      if (!prontoRef.current) {
        pendente.current = tokens;
        return true;
      }
      const enviado = enviarGlosa(janela, playerOrigin, tokens);
      if (enviado) setEstado((atual) => ({ ...atual, tocando: true, progresso: null }));
      return enviado;
    },
    [iframe, playerOrigin],
  );

  return { ...estado, sinalizar };
}
