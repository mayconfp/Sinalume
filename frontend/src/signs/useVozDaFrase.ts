/**
 * Voz da frase (docs/architecture.md): a frase montada a partir dos sinais é lida em voz alta,
 * para quem ouve. Ligada por padrão; a escolha fica só na memória da tela (nada no armazenamento do
 * navegador). Só a frase do LLM é lida: a glosa de quando ele falha não vira voz.
 *
 * O som toca pela Web Audio (decodeAudioData), sem URL de blob nem elemento <audio>: o CSP do app
 * continua com media-src 'none'. O navegador só libera som depois de um toque, por isso `preparar()`
 * é chamado no próprio toque, antes de qualquer espera.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "../api/client";
import { falarFrase } from "../api/fala";

export type EstadoVoz = "parada" | "carregando" | "tocando";

function mensagem(error: unknown): string {
  if (error instanceof ApiError && error.code === "muitas_tentativas") return "Limite de voz atingido por agora.";
  return "Não deu para tocar a voz. A frase continua na tela.";
}

export function useVozDaFrase() {
  const [ligada, setLigada] = useState(true);
  const [estado, setEstado] = useState<EstadoVoz>("parada");
  const [erro, setErro] = useState<string | null>(null);
  const contexto = useRef<AudioContext | null>(null);
  const fonte = useRef<AudioBufferSourceNode | null>(null);
  const pedido = useRef<AbortController | null>(null);

  const silenciar = useCallback(() => {
    pedido.current?.abort();
    pedido.current = null;
    const atual = fonte.current;
    fonte.current = null;
    if (atual !== null) {
      atual.onended = null;
      try {
        atual.stop();
      } catch {
        // Já tinha parado.
      }
    }
  }, []);

  const parar = useCallback(() => {
    silenciar();
    setEstado("parada");
  }, [silenciar]);

  /** Chamar no toque, antes de qualquer await. Devolve null se o navegador não tiver Web Audio. */
  const preparar = useCallback((): AudioContext | null => {
    if (typeof AudioContext === "undefined") return null;
    contexto.current ??= new AudioContext();
    contexto.current.resume().catch(() => undefined);
    return contexto.current;
  }, []);

  const falar = useCallback(
    async (texto: string) => {
      const ctx = preparar();
      if (ctx === null) {
        setErro("Este navegador não toca a voz.");
        return;
      }
      silenciar();
      const controle = new AbortController();
      pedido.current = controle;
      setErro(null);
      setEstado("carregando");
      try {
        const dados = await falarFrase(texto, controle.signal);
        const audio = await ctx.decodeAudioData(dados);
        if (controle.signal.aborted) return;
        const no = ctx.createBufferSource();
        no.buffer = audio;
        no.connect(ctx.destination);
        no.onended = () => {
          if (fonte.current === no) {
            fonte.current = null;
            setEstado("parada");
          }
        };
        fonte.current = no;
        no.start();
        setEstado("tocando");
      } catch (error) {
        if (controle.signal.aborted) return;
        setEstado("parada");
        setErro(mensagem(error));
      } finally {
        if (pedido.current === controle) pedido.current = null;
      }
    },
    [preparar, silenciar],
  );

  const alternar = useCallback(
    (valor: boolean) => {
      setLigada(valor);
      if (!valor) parar();
    },
    [parar],
  );

  useEffect(() => {
    // Aba oculta: a voz para (como o microfone e a câmera).
    const aoMudar = () => {
      if (document.visibilityState === "hidden") parar();
    };
    document.addEventListener("visibilitychange", aoMudar);
    return () => {
      document.removeEventListener("visibilitychange", aoMudar);
      silenciar();
      const ctx = contexto.current;
      contexto.current = null;
      ctx?.close().catch(() => undefined);
    };
  }, [parar, silenciar]);

  return { ligada, alternar, estado, erro, preparar, falar, parar };
}

export type VozDaFrase = ReturnType<typeof useVozDaFrase>;
