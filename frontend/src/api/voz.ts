import { z } from "../lib/zod";
import { isGlossToken, MAX_GLOSS_TOKENS } from "../player/alphabet";
import { request } from "./client";

/** O Whisper pode levar alguns segundos; a API responde 503 no próprio limite (30 s). */
export const TEMPO_LIMITE_VOZ_MS = 45_000;

export const ResultadoVoz = z
  .object({
    texto: z.string().max(2_000),
    glosa: z.string().max(MAX_GLOSS_TOKENS * 106),
    tokens: z.array(z.string()).max(MAX_GLOSS_TOKENS),
    modo: z.enum(["regras", "neural"]),
    duracao_segundos: z.number().min(0).max(120),
  })
  // Defesa em profundidade: a glosa só segue para o player se cada token estiver no alfabeto.
  .refine((dados) => dados.tokens.every(isGlossToken), { message: "token fora do alfabeto de glosa" });

export type ResultadoVoz = z.infer<typeof ResultadoVoz>;

/** Áudio gravado → texto e glosa. O áudio vai como corpo bruto (WebM/Opus) e não é guardado. */
export function vozParaGlosa(audio: Blob, signal?: AbortSignal): Promise<ResultadoVoz> {
  return request("/speech/gloss", ResultadoVoz, {
    method: "POST",
    body: audio,
    timeoutMs: TEMPO_LIMITE_VOZ_MS,
    ...(signal ? { signal } : {}),
  });
}

export const Transcricao = z.object({
  texto: z.string().max(2_000),
  duracao_segundos: z.number().min(0).max(120),
});
export type Transcricao = z.infer<typeof Transcricao>;

/** Áudio gravado → só o texto (legenda da chamada). O áudio vai como corpo bruto e não é guardado. */
export function transcrever(audio: Blob, signal?: AbortSignal): Promise<Transcricao> {
  return request("/speech/transcribe", Transcricao, {
    method: "POST",
    body: audio,
    timeoutMs: TEMPO_LIMITE_VOZ_MS,
    ...(signal ? { signal } : {}),
  });
}
