/**
 * Prévia da própria câmera no camarim, antes de entrar na sala (docs/architecture.md).
 * - Liga só pelo toque em "Ver minha câmera" e pede só o vídeo, nunca o microfone.
 * - Para ao desligar, ao sair da tela (inclusive trocar de rota) e com a aba oculta.
 * - A track não é passada para a sala: ao entrar, a sala pede a própria câmera.
 */
import { useCallback, useEffect, useRef, useState } from "react";

export type ErroPrevia = "permissao" | "sem_suporte" | null;

export function usePrevia() {
  const video = useRef<HTMLVideoElement | null>(null);
  const fluxo = useRef<MediaStream | null>(null);
  // Cada pedido tem um número: um pedido que volta depois de desligar (ou de outro pedido) é descartado.
  const pedido = useRef(0);
  const [ligada, setLigada] = useState(false);
  const [erro, setErro] = useState<ErroPrevia>(null);

  const desligar = useCallback(() => {
    pedido.current += 1;
    for (const track of fluxo.current?.getTracks() ?? []) track.stop();
    fluxo.current = null;
    if (video.current) video.current.srcObject = null;
    setLigada(false);
  }, []);

  const ligar = useCallback(async () => {
    if (fluxo.current) return;
    // Fora de contexto seguro (http fora de localhost) o navegador não expõe mediaDevices.
    const dispositivos = navigator.mediaDevices as MediaDevices | undefined;
    if (typeof dispositivos?.getUserMedia !== "function") {
      setErro("sem_suporte");
      return;
    }
    pedido.current += 1;
    const meu = pedido.current;
    setErro(null);
    try {
      const stream = await dispositivos.getUserMedia({
        video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } },
        audio: false,
      });
      if (meu !== pedido.current) {
        for (const track of stream.getTracks()) track.stop();
        return;
      }
      fluxo.current = stream;
      if (video.current) {
        video.current.srcObject = stream;
        video.current.play().catch(() => undefined);
      }
      setLigada(true);
    } catch {
      if (meu === pedido.current) setErro("permissao");
    }
  }, []);

  // Aba oculta e saída da tela: a câmera para de verdade.
  useEffect(() => {
    const aoMudar = () => {
      if (document.visibilityState === "hidden") desligar();
    };
    document.addEventListener("visibilitychange", aoMudar);
    return () => {
      document.removeEventListener("visibilitychange", aoMudar);
      desligar();
    };
  }, [desligar]);

  return { video, ligada, erro, ligar, desligar };
}
