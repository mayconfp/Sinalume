import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { TAMANHO_PONTOS, TAMANHO_TENSOR } from "../signs/mensagens";
import { AudioContextFalso, instalarAudio, wavFalso } from "../test/audio";
import { definirCookieCsrf, fakeFetch } from "../test/fetch";
import { MediaRecorderFalso, TrackFalsa } from "../test/midia";

const PLAYER = "http://127.0.0.1:8001";
const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};
const XSS = '<img src=x onerror="window.xss=1">';

class WorkerFalso extends EventTarget {
  static ultimo: WorkerFalso | null = null;
  enviadas: unknown[] = [];
  terminate = vi.fn();
  constructor() {
    super();
    WorkerFalso.ultimo = this;
  }
  postMessage(mensagem: unknown) {
    this.enviadas.push(mensagem);
  }
  responder(data: unknown) {
    act(() => {
      this.dispatchEvent(new MessageEvent("message", { data }));
    });
  }
}

vi.mock("../signs/trustedWorker", () => ({
  criarWorker: () => new WorkerFalso(),
}));

/** Microfone e câmera falsos: cada pedido devolve uma track nova, guardada para conferir o stop. */
function instalarDispositivos() {
  const microfones: TrackFalsa[] = [];
  const cameras: TrackFalsa[] = [];
  const getUserMedia = vi.fn((pedido: MediaStreamConstraints) => {
    const track = new TrackFalsa();
    if (pedido.video) cameras.push(track);
    else microfones.push(track);
    return Promise.resolve({ getTracks: () => [track], getAudioTracks: () => [track], getVideoTracks: () => [track] });
  });
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
  vi.stubGlobal("MediaRecorder", MediaRecorderFalso);
  vi.stubGlobal("Worker", WorkerFalso);
  vi.stubGlobal("createImageBitmap", vi.fn(() => Promise.reject(new Error("sem quadros no teste"))));
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
  MediaRecorderFalso.ultimo = null;
  return { getUserMedia, microfones, cameras };
}

function definirOrigemDoPlayer(origem: string | null) {
  document.head.querySelectorAll('meta[name="sinalume-player-origin"]').forEach((meta) => {
    meta.remove();
  });
  if (origem === null) return;
  const meta = document.createElement("meta");
  meta.setAttribute("name", "sinalume-player-origin");
  meta.setAttribute("content", origem);
  document.head.append(meta);
}

/** Abre a tela e avisa que o avatar está pronto (mensagem da origem e da janela do player). */
async function abrir() {
  const escutar = vi.spyOn(window, "addEventListener");
  const tela = render(
    <MemoryRouter initialEntries={["/conversa"]}>
      <App />
    </MemoryRouter>,
  );
  const iframe = await screen.findByTitle<HTMLIFrameElement>("Avatar sinalizando em Libras");
  await waitFor(() => {
    expect(escutar).toHaveBeenCalledWith("message", expect.any(Function));
  });
  escutar.mockRestore();
  act(() => {
    window.dispatchEvent(new MessageEvent("message", { data: { tipo: "pronto" }, origin: PLAYER, source: iframe.contentWindow }));
  });
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Gravar" })).not.toHaveAttribute("aria-disabled");
  });
  return { ...tela, iframe };
}

/** O worker manda um sinal, com quadros suficientes para o reconhecimento não pausar. */
function sinalDoWorker(worker: WorkerFalso) {
  let agora = 1_000;
  const relogio = vi.spyOn(performance, "now").mockImplementation(() => agora);
  for (let i = 0; i <= 20; i++) {
    agora = 1_000 + i * 30;
    worker.responder({
      tipo: "processado", maos: true, corpo: true, bracos: true, rosto: false,
      pontos: new Float32Array(TAMANHO_PONTOS).fill(Number.NaN),
      cabeca: new Float32Array(3).fill(Number.NaN), recorte: new Float32Array(4).fill(Number.NaN), tempos: Float32Array.of(20, 10, Number.NaN),
    });
  }
  relogio.mockRestore();
  worker.responder({ tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR), quadros: 40, duracaoMs: 1300 });
}

async function ligarCameraEReconhecer(sinal: string) {
  await userEvent.click(screen.getByRole("button", { name: "Ligar câmera" }));
  const worker = WorkerFalso.ultimo;
  if (worker === null) throw new Error("worker não criado");
  worker.responder({ tipo: "pronto", delegado: "CPU" });
  sinalDoWorker(worker);
  await screen.findByText(sinal, { selector: "li" });
  return worker;
}

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
  definirOrigemDoPlayer(PLAYER);
  WorkerFalso.ultimo = null;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  definirOrigemDoPlayer(null);
});

describe("tela Conversa", () => {
  it("mostra o aviso fixo da tradução automática, com o link para os Termos", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    instalarDispositivos();
    await abrir();
    const aviso = screen.getByText(/não substitui intérprete de Libras/).closest('[role="note"]');
    expect(aviso).not.toBeNull();
    expect(screen.getByRole("link", { name: "Saiba mais" })).toHaveAttribute("href", "/termos#traducao-automatica");
  });

  it("nada de câmera nem de microfone ao abrir: só pelo toque", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const { getUserMedia } = instalarDispositivos();
    await abrir();
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(WorkerFalso.ultimo).toBeNull();
    expect(screen.getByText(/Cada fala aparece aqui/)).toBeInTheDocument();
  });

  it("a fala vira texto na conversa (nunca HTML) e a glosa vai para o avatar", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/speech/gloss": {
        status: 200,
        body: { texto: XSS, glosa: "EU IR [PONTO]", tokens: ["EU", "IR", "[PONTO]"], modo: "regras", duracao_segundos: 2 },
      },
    });
    instalarDispositivos();
    const { iframe } = await abrir();
    const postMessage = vi.spyOn(iframe.contentWindow as Window, "postMessage");
    const usuario = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await usuario.click(screen.getByRole("button", { name: "Gravar" }));
    vi.setSystemTime(Date.now() + 2000);
    await usuario.click(await screen.findByRole("button", { name: "Parar" }));
    const conversa = within(await screen.findByRole("list", { name: "Falas da conversa" }));
    expect(conversa.getByText(XSS)).toBeInTheDocument();
    expect(conversa.getByText("Sinais: EU IR [PONTO]")).toBeInTheDocument();
    expect(document.querySelector("img[src='x']")).toBeNull();
    expect(postMessage).toHaveBeenCalledWith({ tipo: "glosa", texto: "EU IR [PONTO]" }, PLAYER);
  });

  it("ligar a câmera durante a gravação descarta o áudio e solta o microfone", async () => {
    const { chamadas } = fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const { microfones } = instalarDispositivos();
    await abrir();
    await userEvent.click(screen.getByRole("button", { name: "Gravar" }));
    await screen.findByRole("button", { name: "Parar" });
    await userEvent.click(screen.getByRole("button", { name: "Ligar câmera" }));
    expect(microfones[0]?.stop).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Gravar" })).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/speech/gloss")).toBe(false);
  });

  it("gravar com a câmera ligada desliga a câmera e encerra o worker", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const { cameras } = instalarDispositivos();
    await abrir();
    await userEvent.click(screen.getByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    await userEvent.click(screen.getByRole("button", { name: "Gravar" }));
    expect(cameras[0]?.stop).toHaveBeenCalled();
    expect(worker?.terminate).toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: "Parar" })).toBeInTheDocument();
  });

  it("Montar frase: a frase vai para o lado Português e para a conversa, como texto, e os sinais limpam", async () => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/classificar": { status: 200, body: { sinal: "OI", candidatos: [{ sinal: "OI", probabilidade: 0.9 }] } },
      "/translation/sentence": { status: 200, body: { frase: XSS, glosa: "OI" } },
    });
    instalarDispositivos();
    await abrir();
    await ligarCameraEReconhecer("OI");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    expect(await screen.findAllByText(XSS)).toHaveLength(2); // a frase grande e a linha da conversa
    expect(document.querySelector("img[src='x']")).toBeNull();
    expect(screen.queryByText("OI", { selector: "li" })).toBeNull();
    expect(screen.getByText("Os sinais aparecem aqui.")).toBeInTheDocument();
  });

  it("a frase vinda dos sinais é lida em voz alta, e gravar para a voz (o microfone não ouve o aparelho)", async () => {
    instalarAudio();
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/classificar": { status: 200, body: { sinal: "OI", candidatos: [{ sinal: "OI", probabilidade: 0.9 }] } },
      "/translation/sentence": { status: 200, body: { frase: "Oi.", glosa: "OI" } },
      "/tts/speak": { status: 200, bruto: wavFalso(), headers: { "Content-Type": "audio/wav" } },
    });
    instalarDispositivos();
    await abrir();
    await ligarCameraEReconhecer("OI");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findByRole("button", { name: "Parar a voz" });
    expect(JSON.parse(chamadas.find((c) => c.path === "/tts/speak")?.init.body as string)).toEqual({ texto: "Oi." });
    const fonte = AudioContextFalso.ultimo?.fontes[0];
    expect(fonte?.start).toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Gravar" }));
    expect(fonte?.stop).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Ouvir de novo" })).toBeInTheDocument();
  });

  it("se o LLM falhar, a conversa mostra a glosa com o aviso, nunca uma frase inventada", async () => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/classificar": { status: 200, body: { sinal: "OI", candidatos: [{ sinal: "OI", probabilidade: 0.9 }] } },
      "/translation/sentence": { status: 503, body: { detail: "indisponível" } },
    });
    instalarDispositivos();
    await abrir();
    await ligarCameraEReconhecer("OI");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    expect(await screen.findByText("Não deu para montar a frase. Os sinais foram:")).toBeInTheDocument();
    expect(screen.getAllByText("OI")).not.toHaveLength(0);
  });

  it("nada da conversa vai para o armazenamento do navegador, e sair da tela solta a câmera", async () => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/classificar": { status: 200, body: { sinal: "OI", candidatos: [{ sinal: "OI", probabilidade: 0.9 }] } },
      "/translation/sentence": { status: 200, body: { frase: "Oi.", glosa: "OI" } },
    });
    const guardar = vi.spyOn(Storage.prototype, "setItem");
    const { cameras } = instalarDispositivos();
    const { unmount } = await abrir();
    await ligarCameraEReconhecer("OI");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findAllByText("Oi.");
    unmount();
    expect(guardar).not.toHaveBeenCalled();
    expect(cameras[0]?.stop).toHaveBeenCalled();
  });

  it("Limpar conversa apaga as falas da tela", async () => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/classificar": { status: 200, body: { sinal: "OI", candidatos: [{ sinal: "OI", probabilidade: 0.9 }] } },
      "/translation/sentence": { status: 200, body: { frase: "Oi.", glosa: "OI" } },
    });
    instalarDispositivos();
    await abrir();
    await ligarCameraEReconhecer("OI");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findAllByText("Oi.");
    await userEvent.click(screen.getByRole("button", { name: "Limpar conversa" }));
    expect(screen.getByText(/Cada fala aparece aqui/)).toBeInTheDocument();
  });
});
