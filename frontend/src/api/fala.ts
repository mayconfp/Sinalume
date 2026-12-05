import { requestBytes } from "./client";

/** O servidor limita a frase a 300 caracteres (uns 25 s de voz, ~1,1 MB em WAV de 22 kHz). */
export const MAX_BYTES_FALA = 4 * 1_048_576;
export const TEMPO_LIMITE_FALA_MS = 20_000;

/** WAV de verdade: "RIFF", tamanho, "WAVE" e ao menos o cabeçalho de 44 bytes. */
export function ehWav(dados: ArrayBuffer): boolean {
  if (dados.byteLength < 44) return false;
  const bytes = new Uint8Array(dados, 0, 12);
  const texto = (inicio: number) => String.fromCharCode(...bytes.subarray(inicio, inicio + 4));
  return texto(0) === "RIFF" && texto(8) === "WAVE";
}

/** Frase em português → voz (WAV), sintetizada no servidor. Nada é guardado, nem lá nem aqui. */
export function falarFrase(texto: string, signal?: AbortSignal): Promise<ArrayBuffer> {
  return requestBytes(
    "/tts/speak",
    { tipo: "audio/wav", maxBytes: MAX_BYTES_FALA, formatoOk: ehWav },
    { method: "POST", json: { texto }, timeoutMs: TEMPO_LIMITE_FALA_MS, ...(signal ? { signal } : {}) },
  );
}
