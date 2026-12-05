import { z } from "../lib/zod";
import { isGlossToken, MAX_TOKEN_CHARS } from "../player/alphabet";
import { request } from "./client";

/** O mesmo limite do backend (translation/schemas.py). */
export const MAX_TOKENS_FRASE = 40;

export const Frase = z.object({
  frase: z.string().min(1).max(300),
  glosa: z.string().max(MAX_TOKENS_FRASE * (MAX_TOKEN_CHARS + 1)),
});

export type Frase = z.infer<typeof Frase>;

/** Os sinais que podem ir à API: só os do alfabeto de glosa, sem o "nenhum sinal", e os últimos 40. */
export function tokensParaFrase(sinais: readonly string[]): string[] {
  return sinais.filter((sinal) => sinal !== "_NENHUM" && isGlossToken(sinal)).slice(-MAX_TOKENS_FRASE);
}

/** Sinais reconhecidos (glosa) → frase em português, montada pelo LLM no servidor (docs/ai-and-translation.md). */
export function montarFrase(tokens: string[], signal?: AbortSignal): Promise<Frase> {
  return request("/translation/sentence", Frase, {
    method: "POST",
    json: { tokens },
    ...(signal ? { signal } : {}),
  });
}
