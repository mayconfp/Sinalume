import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { codificarLegenda, TOPICO_LEGENDA } from "../api/legenda";
import { definirCookieCsrf, fakeFetch, headerDe } from "../test/fetch";
import { ConnectionQuality, DisconnectReason, instalarLiveKit, niveisDeLog, RoomEvent, RoomFalsa } from "../test/livekit";
import { instalarMidia } from "../test/midia";

vi.mock("livekit-client", async () => (await import("../test/livekit")).livekitFalso);

const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};
const ID = "11111111-1111-4111-8111-111111111111";
const TOKEN_CONVITE = "a".repeat(43);
const LINK = `https://app.sinalume.test/chamada/entrar#convite=${TOKEN_CONVITE}`;
// Matriz de QR válida no formato (21 x 21, só "0" e "1"); o conteúdo não importa para a tela.
const QR = Array.from({ length: 21 }, (_, y) => Array.from({ length: 21 }, (_, x) => String((x + y) % 2)).join(""));

function chamada(extra: Record<string, unknown> = {}) {
  return {
    id: ID,
    role: "host",
    expires_at: "2026-12-04T23:00:00Z",
    ended: false,
    has_guest: false,
    other_present: false,
    ...extra,
  };
}

function rotas(extra: Parameters<typeof fakeFetch>[0] = {}) {
  return fakeFetch({
    "/auth/me": { status: 200, body: USUARIO },
    "/rooms": { status: 201, body: chamada() },
    [`/rooms/${ID}`]: { status: 200, body: chamada() },
    [`/rooms/${ID}/invites`]: { status: 201, body: { url: LINK, expires_at: "2026-12-04T21:15:00Z", qr: QR } },
    [`/rooms/${ID}/token`]: { status: 200, body: { url: "wss://lk.sinalume.test", token: "x".repeat(40) } },
    [`/rooms/${ID}/end`]: { status: 200, body: chamada({ ended: true }) },
    ...extra,
  });
}

function abrir(rota = "/chamada") {
  return render(
    <StrictMode>
      <MemoryRouter initialEntries={[rota]}>
        <App />
      </MemoryRouter>
    </StrictMode>,
  );
}

async function entrarNaSala() {
  await userEvent.click(await screen.findByRole("button", { name: "Entrar na sala" }));
  await screen.findByRole("button", { name: "Sair da sala" });
  const sala = RoomFalsa.ultima;
  if (sala === null) throw new Error("sala não criada");
  return sala;
}

function receberLegenda(sala: RoomFalsa, texto: string) {
  act(() => {
    sala.emitir(RoomEvent.DataReceived, codificarLegenda("fala", texto), { identity: "outro" }, 0, TOPICO_LEGENDA);
  });
}

/** O palco é o pai do vídeo da outra pessoa. */
function palco(): HTMLElement {
  const pai = screen.getByLabelText("Vídeo da outra pessoa").parentElement;
  if (pai === null) throw new Error("sem palco");
  return pai;
}

function ocultarAba(oculta: boolean) {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (oculta ? "hidden" : "visible") });
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
  instalarLiveKit();
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
});

afterEach(() => {
  ocultarAba(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("tela Chamada", () => {
  it("nova chamada cria pela API com CSRF e mostra o convite e a sala", async () => {
    const { chamadas } = rotas();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Nova chamada" }));
    await screen.findByRole("button", { name: "Gerar link de convite" });
    const criar = chamadas.find((c) => c.path === "/rooms");
    expect(criar?.init.method).toBe("POST");
    expect(headerDe(criar, "X-CSRF-Token")).toBe("csrf-1");
    expect(screen.getByRole("button", { name: "Entrar na sala" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Chamada" })).toHaveAttribute("aria-current", "page");
  });

  it("o link do convite aparece como texto, copia e não vai para o storage", async () => {
    rotas();
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Gerar link de convite" }));
    const campo = await screen.findByLabelText("Link do convite");
    expect(campo).toHaveValue(LINK);
    expect(campo).toHaveAttribute("readonly");
    await userEvent.click(screen.getByRole("button", { name: "Copiar link" }));
    expect(writeText).toHaveBeenCalledWith(LINK);
    expect(await screen.findByRole("button", { name: "Copiado" })).toBeInTheDocument();
    expect(setItem).not.toHaveBeenCalled();
  });

  it("câmera e microfone só ligam no toque em Entrar na sala, com indicador visível", async () => {
    const { chamadas } = rotas();
    abrir(`/chamada?c=${ID}`);
    await screen.findByRole("button", { name: "Entrar na sala" });
    expect(RoomFalsa.ultima).toBeNull();
    const sala = await entrarNaSala();
    expect(sala.connect).toHaveBeenCalledWith("wss://lk.sinalume.test", "x".repeat(40));
    expect(sala.localParticipant.setCameraEnabled).toHaveBeenCalledWith(true);
    expect(sala.localParticipant.setMicrophoneEnabled).toHaveBeenCalledWith(true);
    expect(headerDe(chamadas.find((c) => c.path === `/rooms/${ID}/token`), "X-CSRF-Token")).toBe("csrf-1");
    expect(screen.getByText("Transmitindo: câmera e microfone")).toBeInTheDocument();
    expect(screen.getByText("Esperando a outra pessoa entrar.")).toBeInTheDocument();
    // O microfone para de verdade quando é desligado (indicador do navegador apaga).
    expect(sala.opcoes).toMatchObject({ publishDefaults: { stopMicTrackOnMute: true } });
  });

  it("o LiveKit fica em silêncio sem gravar o nível de log no storage", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    await entrarNaSala();
    expect(niveisDeLog.length).toBeGreaterThan(0);
    expect(niveisDeLog.every((n) => n.nivel === "silent" && n.persistir === false)).toBe(true);
  });

  it("o vídeo da outra pessoa é anexado quando ela entra", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    let video: ReturnType<RoomFalsa["outroEntra"]> | undefined;
    act(() => {
      video = sala.outroEntra();
    });
    expect(video?.attach).toHaveBeenCalledWith(screen.getByLabelText("Vídeo da outra pessoa"));
    expect(screen.queryByText("Esperando a outra pessoa entrar.")).not.toBeInTheDocument();
  });

  it("desligar a câmera e o microfone pelos botões de alternar da barra", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    const camera = await screen.findByRole("button", { name: "Câmera", pressed: true });
    await userEvent.click(camera);
    expect(sala.localParticipant.setCameraEnabled).toHaveBeenLastCalledWith(false);
    await userEvent.click(screen.getByRole("button", { name: "Microfone", pressed: true }));
    expect(sala.localParticipant.setMicrophoneEnabled).toHaveBeenLastCalledWith(false);
    expect(await screen.findByText("Câmera e microfone desligados")).toBeInTheDocument();
    // O nome fica o mesmo; o estado vem do aria-pressed (e o próprio vídeo some).
    expect(screen.getByRole("button", { name: "Câmera", pressed: false })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Seu vídeo/ })).not.toBeInTheDocument();
  });

  it("aba oculta para câmera e microfone sem derrubar a sala; ao voltar, religa com um toque", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    ocultarAba(true);
    await waitFor(() => {
      expect(sala.localParticipant.isCameraEnabled).toBe(false);
    });
    expect(sala.localParticipant.isMicrophoneEnabled).toBe(false);
    expect(sala.disconnect).not.toHaveBeenCalled();
    ocultarAba(false);
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera e microfone de novo" }));
    expect(sala.localParticipant.isCameraEnabled).toBe(true);
    expect(sala.localParticipant.isMicrophoneEnabled).toBe(true);
  });

  it("sair da sala e trocar de rota desconectam e param as tracks", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const primeira = await entrarNaSala();
    await userEvent.click(screen.getByRole("button", { name: "Sair da sala" }));
    expect(primeira.disconnect).toHaveBeenCalledWith(true);
    expect(await screen.findByRole("button", { name: "Entrar na sala" })).toBeInTheDocument();

    const segunda = await entrarNaSala();
    await userEvent.click(screen.getByRole("link", { name: "Falar" }));
    await waitFor(() => {
      expect(segunda.disconnect).toHaveBeenCalledWith(true);
    });
  });

  it("encerrar para todos chama a API e mostra a chamada encerrada", async () => {
    const { chamadas } = rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    await userEvent.click(screen.getByRole("button", { name: "Encerrar para todos" }));
    expect(await screen.findByRole("heading", { name: "Chamada encerrada" })).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === `/rooms/${ID}/end` && c.init.method === "POST")).toBe(true);
    expect(sala.disconnect).toHaveBeenCalled();
  });

  it("convidado não vê convite nem encerrar; ao ser encerrada pelo outro lado, avisa", async () => {
    rotas({ [`/rooms/${ID}`]: { status: 200, body: chamada({ role: "guest", has_guest: true }) } });
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    expect(screen.queryByRole("button", { name: "Gerar link de convite" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Encerrar para todos" })).not.toBeInTheDocument();
    act(() => {
      sala.emitir(RoomEvent.Disconnected, DisconnectReason.ROOM_DELETED);
    });
    expect(await screen.findByText("Quem criou a chamada encerrou.")).toBeInTheDocument();
  });

  it("câmera bloqueada mostra o que fazer", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    sala.localParticipant.falharMidia = new DOMException("negado", "NotAllowedError");
    await userEvent.click(await screen.findByRole("button", { name: "Câmera", pressed: true }));
    await userEvent.click(await screen.findByRole("button", { name: "Câmera", pressed: false }));
    expect(await screen.findByText(/Câmera ou microfone bloqueados/)).toBeInTheDocument();
  });

  it("falha ao conectar mostra erro e não deixa a sala aberta", async () => {
    rotas();
    RoomFalsa.falharConexao = true;
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Entrar na sala" }));
    expect(await screen.findByText(/Não foi possível conectar à sala/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Entrar na sala" })).toBeInTheDocument();
  });

  it("id que não é UUID no endereço é ignorado, sem chamar a API", async () => {
    const { chamadas } = rotas();
    abrir("/chamada?c=../../auth/me");
    expect(await screen.findByRole("button", { name: "Nova chamada" })).toBeInTheDocument();
    expect(chamadas.some((c) => c.path.startsWith("/rooms/"))).toBe(false);
  });

  it("chamada que não é da pessoa mostra não encontrada", async () => {
    rotas({ [`/rooms/${ID}`]: { status: 404, body: { detail: "Chamada não encontrada" } } });
    abrir(`/chamada?c=${ID}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("Chamada não encontrada.");
  });

  it("resposta com link de outro esquema é recusada pelo schema", async () => {
    rotas({
      [`/rooms/${ID}/invites`]: { status: 201, body: { url: "javascript:alert(1)", expires_at: "x" } },
    });
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Gerar link de convite" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByLabelText("Link do convite")).not.toBeInTheDocument();
  });
});

describe("camarim", () => {
  it("a prévia só liga pelo toque, pede só o vídeo e para ao entrar na sala", async () => {
    rotas();
    const { track, getUserMedia } = instalarMidia();
    abrir(`/chamada?c=${ID}`);
    await screen.findByRole("button", { name: "Entrar na sala" });
    expect(getUserMedia).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Ver minha câmera" }));
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    expect(getUserMedia).toHaveBeenCalledWith(expect.objectContaining({ audio: false }));
    expect(await screen.findByText("Prévia da câmera ligada")).toBeInTheDocument();
    await entrarNaSala();
    expect(track.stop).toHaveBeenCalled();
  });

  it("a prévia para com a aba oculta, ao desligar e ao trocar de rota", async () => {
    rotas();
    const { track } = instalarMidia();
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Ver minha câmera" }));
    await screen.findByText("Prévia da câmera ligada");
    ocultarAba(true);
    expect(track.stop).toHaveBeenCalledTimes(1);
    ocultarAba(false);
    await userEvent.click(await screen.findByRole("button", { name: "Ver minha câmera" }));
    await userEvent.click(await screen.findByRole("button", { name: "Desligar prévia" }));
    expect(track.stop).toHaveBeenCalledTimes(2);
    await userEvent.click(await screen.findByRole("button", { name: "Ver minha câmera" }));
    await screen.findByText("Prévia da câmera ligada");
    await userEvent.click(screen.getByRole("link", { name: "Falar" }));
    await waitFor(() => {
      expect(track.stop).toHaveBeenCalledTimes(3);
    });
  });

  it("câmera bloqueada na prévia mostra o que fazer", async () => {
    rotas();
    instalarMidia({ negar: true });
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Ver minha câmera" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Câmera bloqueada");
  });

  it("entrar sem microfone e sem câmera: a sala só liga o que foi escolhido", async () => {
    rotas();
    const { track } = instalarMidia();
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Ver minha câmera" }));
    await screen.findByText("Prévia da câmera ligada");
    await userEvent.click(screen.getByRole("button", { name: "Entrar com microfone", pressed: true }));
    await userEvent.click(screen.getByRole("button", { name: "Entrar com câmera", pressed: true }));
    // Desligar a câmera na escolha também para a prévia.
    expect(track.stop).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Ver minha câmera" })).not.toBeInTheDocument();
    const sala = await entrarNaSala();
    expect(sala.localParticipant.setCameraEnabled).not.toHaveBeenCalled();
    expect(sala.localParticipant.setMicrophoneEnabled).not.toHaveBeenCalled();
    expect(screen.getByText("Câmera e microfone desligados")).toBeInTheDocument();
  });

  it("o convite traz o QR do link", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Gerar link de convite" }));
    expect(await screen.findByRole("img", { name: "QR code com o link do convite" })).toBeInTheDocument();
  });

  it("QR fora do formato é recusado pelo schema", async () => {
    rotas({
      [`/rooms/${ID}/invites`]: { status: 201, body: { url: LINK, expires_at: "x", qr: ["<svg onload=alert(1)>"] } },
    });
    abrir(`/chamada?c=${ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Gerar link de convite" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /QR code/ })).not.toBeInTheDocument();
  });
});

describe("sala", () => {
  it("o título da tela continua para o leitor de tela", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    await entrarNaSala();
    expect(screen.getByRole("heading", { level: 1, name: "Chamada" })).toHaveClass("visualmente-oculto");
  });

  it("o próprio vídeo muda de canto a cada toque", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    await entrarNaSala();
    const proprio = await screen.findByRole("button", { name: /^Seu vídeo, em cima, à direita/ });
    await userEvent.click(proprio);
    expect(proprio).toHaveAccessibleName(/^Seu vídeo, embaixo, à direita/);
    await userEvent.click(proprio);
    await userEvent.click(proprio);
    await userEvent.click(proprio);
    expect(proprio).toHaveAccessibleName(/^Seu vídeo, em cima, à direita/);
  });

  it("as 2 últimas legendas ficam sobre o vídeo, como texto e fora da árvore de acessibilidade", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    receberLegenda(sala, "primeira");
    receberLegenda(sala, "segunda");
    receberLegenda(sala, '<img src=x onerror="alert(1)">');
    const sobreposicao = palco().querySelector("ol");
    expect(sobreposicao).toHaveAttribute("aria-hidden", "true");
    expect(sobreposicao?.querySelectorAll("li")).toHaveLength(2);
    expect(sobreposicao).toHaveTextContent('<img src=x onerror="alert(1)">');
    expect(sobreposicao).not.toHaveTextContent("primeira");
    expect(document.querySelector("img")).toBeNull();
    // A lista do painel (aria-live) tem as três.
    expect(screen.getByRole("list", { name: "Legendas da conversa" }).querySelectorAll("li")).toHaveLength(3);
  });

  it("o lume acende em quem tem a vez: fala detectada ou legenda recebida", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    expect(palco()).toHaveAttribute("data-vez", "nao");
    act(() => {
      sala.emitir(RoomEvent.ActiveSpeakersChanged, [{ identity: "outro" }]);
    });
    expect(palco()).toHaveAttribute("data-vez", "sim");
    act(() => {
      sala.emitir(RoomEvent.ActiveSpeakersChanged, [{ identity: "eu" }]);
    });
    expect(palco()).toHaveAttribute("data-vez", "nao");
    expect(screen.getByRole("button", { name: /^Seu vídeo/ })).toHaveAttribute("data-vez", "sim");
    act(() => {
      sala.emitir(RoomEvent.ActiveSpeakersChanged, []);
    });
    receberLegenda(sala, "bom dia");
    expect(palco()).toHaveAttribute("data-vez", "sim");
  });

  it("conexão fraca e reconexão aparecem com texto", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    const sala = await entrarNaSala();
    act(() => {
      sala.emitir(RoomEvent.ConnectionQualityChanged, ConnectionQuality.Poor, { identity: "outro" });
    });
    expect(screen.getByText("Conexão fraca: o vídeo pode travar")).toBeInTheDocument();
    act(() => {
      sala.emitir(RoomEvent.ConnectionQualityChanged, ConnectionQuality.Good, { identity: "outro" });
    });
    expect(screen.queryByText("Conexão fraca: o vídeo pode travar")).not.toBeInTheDocument();
    act(() => {
      sala.emitir(RoomEvent.Reconnecting);
    });
    expect(screen.getByText("Reconectando")).toBeInTheDocument();
    act(() => {
      sala.emitir(RoomEvent.Reconnected);
    });
    expect(screen.queryByText("Reconectando")).not.toBeInTheDocument();
  });

  it("o atalho Legendas leva o foco ao painel", async () => {
    rotas();
    abrir(`/chamada?c=${ID}`);
    await entrarNaSala();
    await userEvent.click(screen.getByRole("button", { name: "Legendas" }));
    expect(screen.getByRole("heading", { name: "Legendas" })).toHaveFocus();
  });
});
