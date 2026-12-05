/** Microfone e MediaRecorder falsos para os testes. */
import { vi } from "vitest";

export class TrackFalsa extends EventTarget {
  readyState: "live" | "ended" = "live";
  stop = vi.fn(() => {
    this.readyState = "ended";
  });
}

export class MediaRecorderFalso {
  static ultimo: MediaRecorderFalso | null = null;
  static isTypeSupported = vi.fn((tipo: string) => tipo === "audio/webm;codecs=opus");
  state: "inactive" | "recording" = "inactive";
  mimeType: string;
  audioBitsPerSecond: number | undefined;
  ondataavailable: ((evento: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;

  constructor(_stream: unknown, opcoes?: { mimeType?: string; audioBitsPerSecond?: number }) {
    this.mimeType = opcoes?.mimeType ?? "";
    this.audioBitsPerSecond = opcoes?.audioBitsPerSecond;
    MediaRecorderFalso.ultimo = this;
  }

  start() {
    this.state = "recording";
  }

  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob(["audio"], { type: this.mimeType }) });
    this.onstop?.();
  }
}

export function instalarMidia(opcoes: { negar?: boolean } = {}) {
  const track = new TrackFalsa();
  const getUserMedia = vi.fn(() =>
    opcoes.negar
      ? Promise.reject(new DOMException("negado", "NotAllowedError"))
      : Promise.resolve({ getTracks: () => [track], getAudioTracks: () => [track] }),
  );
  vi.stubGlobal("MediaRecorder", MediaRecorderFalso);
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
  MediaRecorderFalso.ultimo = null;
  return { track, getUserMedia };
}
