/**
 * "Montar frase": os sinais reconhecidos (só a glosa) vão ao servidor, que monta a frase em português
 * com o LLM (docs/ai-and-translation.md). Se falhar, o resultado é a própria glosa, com o aviso, nunca uma
 * frase inventada.
 */
import { useCallback, useState } from "react";

import { ApiError } from "../api/client";
import { montarFrase } from "../api/traducao";

export type ResultadoFrase = { tipo: "frase"; texto: string } | { tipo: "glosa"; texto: string; aviso: string };

export function useFrase() {
  const [montando, setMontando] = useState(false);

  /** Devolve null se já houver uma frase sendo montada ou se não houver sinais. */
  const montar = useCallback(
    async (tokens: string[]): Promise<ResultadoFrase | null> => {
      if (montando || tokens.length === 0) return null;
      setMontando(true);
      try {
        const resposta = await montarFrase(tokens);
        return { tipo: "frase", texto: resposta.frase };
      } catch (error) {
        const limite = error instanceof ApiError && error.code === "muitas_tentativas";
        return {
          tipo: "glosa",
          texto: tokens.join(" "),
          aviso: limite ? "Limite de frases atingido por agora. Os sinais foram:" : "Não deu para montar a frase. Os sinais foram:",
        };
      } finally {
        setMontando(false);
      }
    },
    [montando],
  );

  return { montando, montar };
}
