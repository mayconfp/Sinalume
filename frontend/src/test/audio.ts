/** Web Audio falsa para os testes (o jsdom não tem AudioContext) e um WAV mínimo. */
import { vi } from "vitest";

export interface FonteFalsa {
  buffer: unknown;
  connect: ReturnType<typeof vi.fn>;
  start: ReturnType<typeof vi.fn>;
  stop: ReturnType<typeof vi.fn>;
  onended: (() => void) | null;
}

export class AudioContextFalso {
  static ultimo: AudioContextFalso | null = null;
  readonly destination = {};
  readonly fontes: FonteFalsa[] = [];
  readonly resume = vi.fn(() => Promise.resolve());
  readonly close = vi.fn(() => Promise.resolve());
  readonly decodeAudioData = vi.fn(() => Promise.resolve({ duration: 0.1 }));

  constructor() {
    AudioContextFalso.ultimo = this;
  }

  createBufferSource(): FonteFalsa {
    const fonte: FonteFalsa = { buffer: null, connect: vi.fn(), start: vi.fn(), stop: vi.fn(), onended: null };
    this.fontes.push(fonte);
    return fonte;
  }
}

export function instalarAudio(): void {
  AudioContextFalso.ultimo = null;
  vi.stubGlobal("AudioContext", AudioContextFalso);
}

/** Cabeçalho WAV de 44 bytes ("RIFF" ... "WAVE") e 100 bytes de silêncio. */
export function wavFalso(): ArrayBuffer {
  const bytes = new Uint8Array(144);
  const ascii = new TextEncoder();
  bytes.set(ascii.encode("RIFF"), 0);
  bytes.set(ascii.encode("WAVE"), 8);
  return bytes.buffer;
}
