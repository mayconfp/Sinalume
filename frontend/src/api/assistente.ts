import { z } from "../lib/zod";
import { isGlossToken, MAX_TOKEN_CHARS } from "../player/alphabet";
import { request } from "./client";

/** Os mesmos limites do backend (assistant/schemas.py). */
export const MAX_PERGUNTA = 500;
const MAX_RESPOSTA = 800;

export const RespostaAssistente = z.object({
  resposta: z.string().min(1).max(MAX_RESPOSTA),
  sinais: z
    .array(
      z.object({
        nome: z.string().min(1).max(MAX_TOKEN_CHARS),
        avatar: z.array(z.string().min(1).max(MAX_TOKEN_CHARS).refine(isGlossToken)).min(1).max(4),
        reconhecido: z.boolean(),
      }),
    )
    .max(5),
});

export type RespostaAssistente = z.infer<typeof RespostaAssistente>;

/**
 * Uma pergunta ao assistente do guia de sinais (docs/adr/011-assistente-com-agno.md). Só a pergunta vai:
 * nunca a conversa, a transcrição ou os sinais reconhecidos. A resposta é sempre mostrada como texto.
 */
export function perguntarAoAssistente(pergunta: string, signal?: AbortSignal): Promise<RespostaAssistente> {
  return request("/assistente/perguntar", RespostaAssistente, {
    method: "POST",
    json: { pergunta },
    timeoutMs: 25_000,
    ...(signal ? { signal } : {}),
  });
}
