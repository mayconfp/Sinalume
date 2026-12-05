/**
 * Legendas da chamada pelo canal de dados do LiveKit (docs/architecture.md).
 * O que chega é dado de outra pessoa: tamanho limitado, JSON validado por schema estrito e sempre
 * mostrado como texto. Nunca vai ao LLM nem a storage.
 */
import { z } from "../lib/zod";

export const TOPICO_LEGENDA = "sinalume-legenda";
export const MAX_BYTES_LEGENDA = 2048;
export const MAX_TEXTO_LEGENDA = 500;

export const Legenda = z.strictObject({
  v: z.literal(1),
  tipo: z.enum(["fala", "sinal", "frase", "glosa"]),
  texto: z.string().trim().min(1).max(MAX_TEXTO_LEGENDA),
});
export type Legenda = z.infer<typeof Legenda>;

const codificador = new TextEncoder();
const decodificador = new TextDecoder("utf-8", { fatal: true });

/** Monta a mensagem; texto longo é cortado no limite (nunca manda mais que MAX_BYTES_LEGENDA). */
export function codificarLegenda(tipo: Legenda["tipo"], texto: string): Uint8Array<ArrayBuffer> | null {
  const limpo = texto.trim().slice(0, MAX_TEXTO_LEGENDA);
  if (limpo.length === 0) return null;
  const bytes = codificador.encode(JSON.stringify({ v: 1, tipo, texto: limpo }));
  return bytes.byteLength <= MAX_BYTES_LEGENDA ? bytes : null;
}

/** Lê a mensagem recebida. Qualquer coisa fora do formato vira null (e é ignorada). */
export function decodificarLegenda(dados: Uint8Array, topico: string | undefined): Legenda | null {
  if (topico !== TOPICO_LEGENDA || dados.byteLength === 0 || dados.byteLength > MAX_BYTES_LEGENDA) return null;
  let json: unknown;
  try {
    json = JSON.parse(decodificador.decode(dados));
  } catch {
    return null;
  }
  const lido = Legenda.safeParse(json);
  return lido.success ? lido.data : null;
}
