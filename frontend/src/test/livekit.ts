/** livekit-client falso para os testes: uma sala em memória, sem rede nem mídia. */
import { vi } from "vitest";

type Ouvinte = (...args: unknown[]) => void;

export const RoomEvent = {
  TrackSubscribed: "trackSubscribed",
  TrackUnsubscribed: "trackUnsubscribed",
  LocalTrackPublished: "localTrackPublished",
  LocalTrackUnpublished: "localTrackUnpublished",
  TrackMuted: "trackMuted",
  TrackUnmuted: "trackUnmuted",
  ParticipantConnected: "participantConnected",
  ParticipantDisconnected: "participantDisconnected",
  Disconnected: "disconnected",
  DataReceived: "dataReceived",
  ActiveSpeakersChanged: "activeSpeakersChanged",
  ConnectionQualityChanged: "connectionQualityChanged",
  Reconnecting: "reconnecting",
  Reconnected: "reconnected",
} as const;

export const ConnectionQuality = {
  Excellent: "excellent",
  Good: "good",
  Poor: "poor",
  Lost: "lost",
  Unknown: "unknown",
} as const;

export const Track = {
  Kind: { Audio: "audio", Video: "video" },
  Source: { Camera: "camera", Microphone: "microphone" },
} as const;

export const DisconnectReason = { CLIENT_INITIATED: 1, ROOM_DELETED: 5 } as const;

export const LoggerNames = { Default: "livekit", Room: "livekit-room" } as const;

export const niveisDeLog: { nome: string; nivel: string; persistir: boolean | undefined }[] = [];

export function getLogger(nome: string) {
  return {
    setLevel: (nivel: string, persistir?: boolean) => {
      niveisDeLog.push({ nome, nivel, persistir });
    },
  };
}

/** Track de mídia falsa: `clone()` devolve outra, para conferir que a gravação usa a cópia. */
export class MidiaFalsa {
  readyState: "live" | "ended" = "live";
  clones: MidiaFalsa[] = [];
  constructor(readonly kind: "audio" | "video") {}
  clone = vi.fn(() => {
    const copia = new MidiaFalsa(this.kind);
    this.clones.push(copia);
    return copia;
  });
  stop = vi.fn(() => {
    this.readyState = "ended";
  });
  addEventListener() {
    return undefined;
  }
}

export class LocalParticipantFalso {
  identity = "eu";
  camera = new MidiaFalsa("video");
  microfone = new MidiaFalsa("audio");
  publicadas: { dados: Uint8Array; opcoes: unknown }[] = [];
  publishData = vi.fn((dados: Uint8Array, opcoes: unknown) => {
    this.publicadas.push({ dados, opcoes });
    return Promise.resolve();
  });
  getTrackPublication(fonte: string) {
    const ligada = fonte === "camera" ? this.isCameraEnabled : this.isMicrophoneEnabled;
    if (!ligada) return undefined;
    return { track: { mediaStreamTrack: fonte === "camera" ? this.camera : this.microfone } };
  }
  isCameraEnabled = false;
  isMicrophoneEnabled = false;
  falharMidia: DOMException | null = null;
  setCameraEnabled = vi.fn((ligar: boolean) => {
    if (ligar && this.falharMidia) return Promise.reject(this.falharMidia);
    this.isCameraEnabled = ligar;
    return Promise.resolve(undefined);
  });
  setMicrophoneEnabled = vi.fn((ligar: boolean) => {
    if (ligar && this.falharMidia) return Promise.reject(this.falharMidia);
    this.isMicrophoneEnabled = ligar;
    return Promise.resolve(undefined);
  });
}

export class RoomFalsa {
  static ultima: RoomFalsa | null = null;
  static falharConexao = false;
  opcoes: unknown;
  ouvintes = new Map<string, Ouvinte[]>();
  remoteParticipants = new Map<string, unknown>();
  localParticipant = new LocalParticipantFalso();
  connect = vi.fn(() =>
    RoomFalsa.falharConexao ? Promise.reject(new Error("sem rede")) : Promise.resolve(),
  );
  disconnect = vi.fn(() => {
    this.localParticipant.isCameraEnabled = false;
    this.localParticipant.isMicrophoneEnabled = false;
    this.emitir(RoomEvent.Disconnected, DisconnectReason.CLIENT_INITIATED);
    return Promise.resolve();
  });

  constructor(opcoes: unknown) {
    this.opcoes = opcoes;
    RoomFalsa.ultima = this;
  }

  on(evento: string, ouvinte: Ouvinte) {
    this.ouvintes.set(evento, [...(this.ouvintes.get(evento) ?? []), ouvinte]);
    return this;
  }

  emitir(evento: string, ...args: unknown[]) {
    for (const ouvinte of this.ouvintes.get(evento) ?? []) ouvinte(...args);
  }

  /** A outra pessoa entra e publica vídeo. */
  outroEntra() {
    this.remoteParticipants.set("outro", { identity: "outro" });
    this.emitir(RoomEvent.ParticipantConnected, { identity: "outro" });
    const video = { kind: "video", attach: vi.fn(), detach: vi.fn(() => []) };
    this.emitir(RoomEvent.TrackSubscribed, video);
    return video;
  }
}

export function instalarLiveKit() {
  RoomFalsa.ultima = null;
  RoomFalsa.falharConexao = false;
  niveisDeLog.length = 0;
}

export const livekitFalso = {
  Room: RoomFalsa,
  RoomEvent,
  ConnectionQuality,
  Track,
  DisconnectReason,
  LoggerNames,
  getLogger,
};
