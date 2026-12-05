/**
 * A sala da videochamada, com o livekit-client (docs/architecture.md).
 * - Câmera e microfone ligam só pelo toque em "Entrar na sala"; ao sair, ao trocar de rota e ao
 *   fechar a tela, a sala é desconectada e as tracks param.
 * - Aba oculta: câmera e microfone param (a track é parada, não só silenciada) e a conexão fica.
 *   Ao voltar, a pessoa religa com um toque.
 * - O LiveKit não escreve no console nem no storage (logs em "silent", sem persistir o nível).
 * - A vez (o lume, docs/architecture.md): quem o detector de fala do LiveKit aponta ou quem mandou legenda
 *   há pouco. Conexão fraca e reconexão viram estados com texto na tela.
 */
import {
  ConnectionQuality,
  DisconnectReason,
  getLogger,
  LoggerNames,
  Room,
  RoomEvent,
  Track,
  type LocalTrackPublication,
  type Participant,
  type RemoteTrack,
} from "livekit-client";
import { useCallback, useEffect, useRef, useState } from "react";

import type { TokenSala } from "../api/chamada";
import { codificarLegenda, decodificarLegenda, TOPICO_LEGENDA, type Legenda } from "../api/legenda";

/** As últimas legendas, só em memória: somem ao sair da tela. */
export const MAX_LEGENDAS = 30;
export interface ItemLegenda extends Legenda {
  id: number;
  de: "voce" | "outro";
}
let proximoId = 0;

/** Sem console: nível "silent" em todos os loggers, sem gravar no localStorage (persist = false). */
export function silenciarLiveKit(): void {
  for (const nome of Object.values(LoggerNames)) getLogger(nome).setLevel("silent", false);
}

export type EstadoSala = "fora" | "conectando" | "na_sala" | "encerrada" | "erro";
export type ErroSala = "permissao" | "conexao" | null;
/** Quem tem a vez: o lume acende no palco (a outra pessoa) ou no próprio vídeo (você). */
export type Vez = "voce" | "outro" | null;
/** O que ligar ao entrar (escolhido no camarim). */
export interface AoEntrar {
  camera: boolean;
  microfone: boolean;
}
/** Uma legenda dá a vez a quem a mandou por este tempo. */
export const VEZ_DA_LEGENDA_MS = 4000;

export function criarSala(): Room {
  return new Room({
    adaptiveStream: true,
    dynacast: true,
    stopLocalTrackOnUnpublish: true,
    disconnectOnPageLeave: true,
    videoCaptureDefaults: { facingMode: "user", resolution: { width: 960, height: 720, frameRate: 24 } },
    audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    // Ao desligar o microfone, a track para de verdade (o indicador do navegador apaga).
    publishDefaults: { stopMicTrackOnMute: true },
  });
}

function erroDeMidia(error: unknown): boolean {
  return error instanceof DOMException && (error.name === "NotAllowedError" || error.name === "NotFoundError" || error.name === "SecurityError");
}

export function useSala() {
  const sala = useRef<Room | null>(null);
  const videoRemoto = useRef<HTMLVideoElement | null>(null);
  // Container do áudio da outra pessoa: o livekit-client cria o <audio> e o remove no detach.
  const audioRemoto = useRef<HTMLDivElement | null>(null);
  const videoLocal = useRef<HTMLVideoElement | null>(null);
  const [estado, setEstado] = useState<EstadoSala>("fora");
  const [erro, setErro] = useState<ErroSala>(null);
  const [camera, setCamera] = useState(false);
  const [microfone, setMicrofone] = useState(false);
  const [outroPresente, setOutroPresente] = useState(false);
  const [videoDoOutro, setVideoDoOutro] = useState(false);
  const [pausadaPelaAba, setPausadaPelaAba] = useState(false);
  const [legendas, setLegendas] = useState<ItemLegenda[]>([]);
  const [vezDaFala, setVezDaFala] = useState<Vez>(null);
  const [vezDaLegenda, setVezDaLegenda] = useState<Vez>(null);
  const relogioDaVez = useRef<number | undefined>(undefined);
  const [conexaoFraca, setConexaoFraca] = useState(false);
  const [reconectando, setReconectando] = useState(false);

  const anotar = useCallback((de: ItemLegenda["de"], legenda: Legenda) => {
    proximoId += 1;
    const item: ItemLegenda = { ...legenda, de, id: proximoId };
    setLegendas((atuais) => [...atuais, item].slice(-MAX_LEGENDAS));
    setVezDaLegenda(de);
    window.clearTimeout(relogioDaVez.current);
    relogioDaVez.current = window.setTimeout(() => {
      setVezDaLegenda(null);
    }, VEZ_DA_LEGENDA_MS);
  }, []);

  const atualizarLocais = useCallback((room: Room) => {
    setCamera(room.localParticipant.isCameraEnabled);
    setMicrofone(room.localParticipant.isMicrophoneEnabled);
  }, []);

  const desconectar = useCallback(() => {
    const room = sala.current;
    sala.current = null;
    if (room) void room.disconnect(true);
    else setEstado((anterior) => (anterior === "encerrada" || anterior === "erro" ? "fora" : anterior));
  }, []);

  const entrar = useCallback(
    async (acesso: TokenSala, ligar: AoEntrar = { camera: true, microfone: true }) => {
      if (sala.current) return;
      silenciarLiveKit();
      setErro(null);
      setEstado("conectando");
      const room = criarSala();
      sala.current = room;
      const atualizarOutro = () => {
        setOutroPresente(room.remoteParticipants.size > 0);
      };
      // Quem está com a conexão fraca (você ou a outra pessoa), por identidade.
      const fracas = new Set<string>();
      const atualizarQualidade = (qualidade: ConnectionQuality, participante: Participant) => {
        if (qualidade === ConnectionQuality.Poor || qualidade === ConnectionQuality.Lost) fracas.add(participante.identity);
        else fracas.delete(participante.identity);
        setConexaoFraca(fracas.size > 0);
      };
      room
        .on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
          if (track.kind === Track.Kind.Video && videoRemoto.current) {
            track.attach(videoRemoto.current);
            setVideoDoOutro(true);
          } else if (track.kind === Track.Kind.Audio && audioRemoto.current) {
            audioRemoto.current.appendChild(track.attach());
          }
        })
        .on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
          for (const elemento of track.detach()) if (elemento instanceof HTMLAudioElement) elemento.remove();
          if (track.kind === Track.Kind.Video) setVideoDoOutro(false);
        })
        .on(RoomEvent.LocalTrackPublished, (publicacao: LocalTrackPublication) => {
          if (publicacao.source === Track.Source.Camera && publicacao.track && videoLocal.current) {
            publicacao.track.attach(videoLocal.current);
          }
          atualizarLocais(room);
        })
        .on(RoomEvent.LocalTrackUnpublished, () => {
          atualizarLocais(room);
        })
        .on(RoomEvent.TrackMuted, () => {
          atualizarLocais(room);
        })
        .on(RoomEvent.TrackUnmuted, () => {
          atualizarLocais(room);
        })
        .on(RoomEvent.DataReceived, (dados: Uint8Array, participante?: Participant, _tipo?: unknown, topico?: string) => {
          // Só de quem está na sala (o servidor também pode mandar dados) e só no formato da legenda.
          if (participante === undefined || participante.identity === room.localParticipant.identity) return;
          const legenda = decodificarLegenda(dados, topico);
          if (legenda !== null) anotar("outro", legenda);
        })
        .on(RoomEvent.ActiveSpeakersChanged, (falantes: Participant[]) => {
          const eu = room.localParticipant.identity;
          const outro = falantes.some((p) => p.identity !== eu);
          setVezDaFala(outro ? "outro" : falantes.some((p) => p.identity === eu) ? "voce" : null);
        })
        .on(RoomEvent.ConnectionQualityChanged, atualizarQualidade)
        .on(RoomEvent.Reconnecting, () => {
          setReconectando(true);
        })
        .on(RoomEvent.Reconnected, () => {
          setReconectando(false);
        })
        .on(RoomEvent.ParticipantConnected, atualizarOutro)
        .on(RoomEvent.ParticipantDisconnected, (participante?: Participant) => {
          atualizarOutro();
          setVideoDoOutro(false);
          if (participante) fracas.delete(participante.identity);
          setConexaoFraca(fracas.size > 0);
        })
        .on(RoomEvent.Disconnected, (motivo?: DisconnectReason) => {
          if (sala.current === room) sala.current = null;
          setOutroPresente(false);
          setVideoDoOutro(false);
          setCamera(false);
          setMicrofone(false);
          setVezDaFala(null);
          setConexaoFraca(false);
          setReconectando(false);
          setEstado(motivo === DisconnectReason.ROOM_DELETED ? "encerrada" : "fora");
        });
      try {
        await room.connect(acesso.url, acesso.token);
      } catch {
        if (sala.current === room) sala.current = null;
        setEstado("erro");
        setErro("conexao");
        return;
      }
      setEstado("na_sala");
      atualizarOutro();
      try {
        if (ligar.camera) await room.localParticipant.setCameraEnabled(true);
        if (ligar.microfone) await room.localParticipant.setMicrophoneEnabled(true);
      } catch (error) {
        setErro(erroDeMidia(error) ? "permissao" : "conexao");
      }
      atualizarLocais(room);
    },
    [anotar, atualizarLocais],
  );

  /** Manda a legenda para o outro lado e mostra aqui também. Devolve false se não deu para enviar. */
  const enviarLegenda = useCallback(
    async (tipo: Legenda["tipo"], texto: string): Promise<boolean> => {
      const room = sala.current;
      const dados = codificarLegenda(tipo, texto);
      if (!room || dados === null) return false;
      try {
        await room.localParticipant.publishData(dados, { reliable: true, topic: TOPICO_LEGENDA });
      } catch {
        return false;
      }
      const legenda = decodificarLegenda(dados, TOPICO_LEGENDA);
      if (legenda !== null) anotar("voce", legenda);
      return true;
    },
    [anotar],
  );

  /** A track que a sala publica (câmera ou microfone), para a gravação e o reconhecimento usarem uma cópia. */
  const trackLocal = useCallback((fonte: "camera" | "microfone"): MediaStreamTrack | undefined => {
    const room = sala.current;
    if (!room) return undefined;
    const origem = fonte === "camera" ? Track.Source.Camera : Track.Source.Microphone;
    return room.localParticipant.getTrackPublication(origem)?.track?.mediaStreamTrack;
  }, []);

  const alternarCamera = useCallback(async () => {
    const room = sala.current;
    if (!room) return;
    try {
      await room.localParticipant.setCameraEnabled(!room.localParticipant.isCameraEnabled);
      setErro(null);
    } catch (error) {
      setErro(erroDeMidia(error) ? "permissao" : "conexao");
    }
    atualizarLocais(room);
  }, [atualizarLocais]);

  const alternarMicrofone = useCallback(async () => {
    const room = sala.current;
    if (!room) return;
    try {
      await room.localParticipant.setMicrophoneEnabled(!room.localParticipant.isMicrophoneEnabled);
      setErro(null);
    } catch (error) {
      setErro(erroDeMidia(error) ? "permissao" : "conexao");
    }
    atualizarLocais(room);
  }, [atualizarLocais]);

  const religar = useCallback(async () => {
    const room = sala.current;
    setPausadaPelaAba(false);
    if (!room) return;
    try {
      await room.localParticipant.setCameraEnabled(true);
      await room.localParticipant.setMicrophoneEnabled(true);
    } catch (error) {
      setErro(erroDeMidia(error) ? "permissao" : "conexao");
    }
    atualizarLocais(room);
  }, [atualizarLocais]);

  // Aba oculta: para câmera e microfone (a conexão continua).
  useEffect(() => {
    const aoMudar = () => {
      const room = sala.current;
      if (document.visibilityState !== "hidden" || !room) return;
      const ligados = room.localParticipant.isCameraEnabled || room.localParticipant.isMicrophoneEnabled;
      if (!ligados) return;
      setPausadaPelaAba(true);
      void Promise.allSettled([
        room.localParticipant.setCameraEnabled(false),
        room.localParticipant.setMicrophoneEnabled(false),
      ]).then(() => {
        atualizarLocais(room);
      });
    };
    document.addEventListener("visibilitychange", aoMudar);
    return () => {
      document.removeEventListener("visibilitychange", aoMudar);
    };
  }, [atualizarLocais]);

  // Sair da tela (inclusive trocar de rota): desconecta e para as tracks.
  useEffect(() => desconectar, [desconectar]);

  useEffect(
    () => () => {
      window.clearTimeout(relogioDaVez.current);
    },
    [],
  );

  return {
    estado,
    erro,
    camera,
    microfone,
    outroPresente,
    videoDoOutro,
    pausadaPelaAba,
    legendas,
    vez: vezDaFala ?? vezDaLegenda,
    conexaoFraca,
    reconectando,
    enviarLegenda,
    trackLocal,
    videoRemoto,
    audioRemoto,
    videoLocal,
    entrar,
    sair: desconectar,
    alternarCamera,
    alternarMicrofone,
    religar,
  };
}
