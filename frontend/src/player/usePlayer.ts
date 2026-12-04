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

/**
 * Se o avatar não fica pronto neste tempo (rede lenta, túnel caído, navegador sem WebGL), o app desiste
 * dele: a voz continua funcionando e a tradução aparece só como texto. Sem isso, o Gravar ficava
 * bloqueado para sempre em "Carregando o avatar".
 */
export const LIMITE_CARREGAR_MS = 90_000;

export function usePlayer(iframe: RefObject<HTMLIFrameElement | null>, playerOrigin: string | null) {
  const [estado, setEstado] = useState<EstadoPlayer>(INICIAL);
  const pendente = useRef<readonly string[] | null>(null);
  const prontoRef = useRef(false);
  const desistiuRef = useRef(false);

  useEffect(() => {
    if (playerOrigin === null) return undefined;
    const limite = window.setTimeout(() => {
      if (prontoRef.current) return;
      desistiuRef.current = true;
      pendente.current = null;
      setEstado((atual) => ({ ...atual, erro: "demorou" }));
    }, LIMITE_CARREGAR_MS);
    const aoReceber = (evento: MessageEvent<unknown>) => {
      const mensagem = lerMensagemDoPlayer(evento, playerOrigin, iframe.current?.contentWindow);
      if (mensagem === null) return;
      switch (mensagem.tipo) {
        case "pronto": {
          // Se o avatar chega depois do limite, volta a ser usado.
          desistiuRef.current = false;
          prontoRef.current = true;
          setEstado((atual) => ({ ...atual, pronto: true, erro: atual.erro === "demorou" ? null : atual.erro }));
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
      window.clearTimeout(limite);
      window.removeEventListener("message", aoReceber);
    };
  }, [iframe, playerOrigin]);

  /** Manda a glosa; se o avatar ainda está carregando, guarda (só em memória) e manda quando ficar pronto. */
  const sinalizar = useCallback(
    (tokens: readonly string[]): boolean => {
      const janela = iframe.current?.contentWindow;
      if (playerOrigin === null || !janela || desistiuRef.current) return false;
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
