/**
 * Ponte app ↔ player do avatar (iframe em outra origem), por postMessage.
 * - App → player: só {tipo: "glosa", texto}, com targetOrigin = origem exata do player.
 * - Player → app: aceito só se vier da origem do player E da janela do iframe, e se passar no
 *   schema estrito. Qualquer outra mensagem é ignorada sem efeito.
 */
import { z } from "../lib/zod";
import { isGlossToken, MAX_GLOSS_TOKENS } from "./alphabet";

export const MensagemDoPlayer = z.discriminatedUnion("tipo", [
  z.object({ tipo: z.literal("pronto") }).strict(),
  z.object({ tipo: z.literal("estado"), tocando: z.boolean() }).strict(),
  z
    .object({
      tipo: z.literal("progresso"),
      atual: z.number().int().min(0).max(MAX_GLOSS_TOKENS),
      total: z.number().int().min(0).max(MAX_GLOSS_TOKENS),
    })
    .strict(),
  z.object({ tipo: z.literal("erro"), codigo: z.string().max(32) }).strict(),
]);

export type MensagemDoPlayer = z.infer<typeof MensagemDoPlayer>;

export function lerMensagemDoPlayer(
  evento: MessageEvent<unknown>,
  playerOrigin: string,
  janelaDoPlayer: Window | null | undefined,
): MensagemDoPlayer | null {
  if (evento.origin !== playerOrigin) return null;
  if (janelaDoPlayer == null || evento.source !== janelaDoPlayer) return null;
  const lida = MensagemDoPlayer.safeParse(evento.data);
  return lida.success ? lida.data : null;
}

/** Manda a glosa ao player. Devolve false (sem enviar) se algum token não for válido. */
export function enviarGlosa(janelaDoPlayer: Window, playerOrigin: string, tokens: readonly string[]): boolean {
  if (tokens.length === 0 || tokens.length > MAX_GLOSS_TOKENS || !tokens.every(isGlossToken)) return false;
  janelaDoPlayer.postMessage({ tipo: "glosa", texto: tokens.join(" ") }, playerOrigin);
  return true;
}
