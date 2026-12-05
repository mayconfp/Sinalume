import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { TAMANHO_PONTOS, TAMANHO_TENSOR } from "../signs/mensagens";
import { definirCookieCsrf, fakeFetch, headerDe } from "../test/fetch";
import { TrackFalsa } from "../test/midia";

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

/** `n` quadros processados ao longo de `ms` milissegundos (relógio da página simulado). */
function processados(worker: WorkerFalso, n: number, ms: number, inicio = 1_000) {
  let agora = inicio;
  const relogio = vi.spyOn(performance, "now").mockImplementation(() => agora);
  const nan = () => Float32Array.of(Number.NaN, Number.NaN, Number.NaN, Number.NaN);
  for (let i = 0; i <= n; i++) {
    agora = inicio + (i * ms) / n;
    worker.responder({
      tipo: "processado", maos: true, corpo: true, bracos: true, rosto: false,
      pontos: new Float32Array(TAMANHO_PONTOS).fill(Number.NaN), cabeca: nan().subarray(0, 3), recorte: nan(),
    });
  }
  relogio.mockRestore();
}

const SINAL = { tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR), quadros: 40, duracaoMs: 1300 };

vi.mock("../signs/trustedWorker", () => ({
  criarWorker: () => new WorkerFalso(),
}));

const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};

function instalarCamera(opcoes: { negar?: boolean } = {}) {
  const track = new TrackFalsa();
  const getUserMedia = vi.fn(() =>
    opcoes.negar
      ? Promise.reject(new DOMException("negado", "NotAllowedError"))
      : Promise.resolve({ getTracks: () => [track], getVideoTracks: () => [track] }),
  );
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
  vi.stubGlobal("Worker", WorkerFalso); // o jsdom não tem Worker (a criação real passa pelo trustedWorker)
  vi.stubGlobal("createImageBitmap", vi.fn(() => Promise.reject(new Error("sem quadros no teste"))));
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
  return { track, getUserMedia };
}

/** Liga a câmera e faz o worker mandar um sinal; espera ele aparecer na lista. */
async function reconhecer(sinal: string) {
  instalarCamera();
  abrir();
  await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
  const worker = WorkerFalso.ultimo;
  if (worker === null) throw new Error("worker não criado");
  worker.responder({ tipo: "pronto" });
  processados(worker, 20, 600);
  worker.responder(SINAL);
  await screen.findByText(sinal, { selector: "li" });
}

function rotasComSinal(sinal: string, traducao: Parameters<typeof fakeFetch>[0][string]) {
  return fakeFetch({
    "/auth/me": { status: 200, body: USUARIO },
    "/signs/classificar": { status: 200, body: { sinal, candidatos: [{ sinal, probabilidade: 0.9 }] } },
    "/translation/sentence": traducao,
  });
}

function abrir() {
  return render(
    <MemoryRouter initialEntries={["/sinalizar"]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
  WorkerFalso.ultimo = null;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("tela Sinalizar", () => {
  it("a câmera só é pedida no clique, sem áudio", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const { getUserMedia } = instalarCamera();
    abrir();
    const botao = await screen.findByRole("button", { name: "Ligar câmera" });
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(WorkerFalso.ultimo).toBeNull();
    await userEvent.click(botao);
    expect(getUserMedia).toHaveBeenCalledWith(expect.objectContaining({ audio: false }));
    expect(WorkerFalso.ultimo?.enviadas).toEqual([{ tipo: "iniciar" }]);
    expect(screen.getByRole("status")).toHaveTextContent("Carregando o reconhecimento");
  });

  it("sinal do worker vai para a API como tensor binário e aparece como texto", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/classificar": { status: 200, body: { sinal: "<b>AZUL</b>", candidatos: [{ sinal: "<b>AZUL</b>", probabilidade: 0.9 }] } },
    });
    instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto" });
    expect(screen.getByRole("status")).toHaveTextContent("Câmera ligada");
    processados(worker, 20, 600); // ~33 quadros por segundo
    worker.responder(SINAL);
    // Texto puro: o HTML da resposta aparece escrito, nunca interpretado
    expect(await screen.findByText("<b>AZUL</b>")).toBeInTheDocument();
    const envio = chamadas.find((c) => c.path === "/signs/classificar");
    expect(envio?.init.method).toBe("POST");
    expect(headerDe(envio, "Content-Type")).toBe("application/octet-stream");
    expect(headerDe(envio, "X-CSRF-Token")).toBe("csrf-1");
  });

  it("computador lento: o sinal não é enviado e a tela avisa", async () => {
    const { chamadas } = fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto" });
    processados(worker, 2, 2_000); // 1 quadro por segundo
    worker.responder(SINAL);
    processados(worker, 2, 2_000, 10_000); // o painel mostra o último sinal na próxima medida
    expect(screen.getByRole("status")).toHaveTextContent("Computador lento");
    expect(screen.getByText("40 quadros em 1.3 s")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/signs/classificar")).toBe(false);
  });

  it("mensagem do worker fora do formato é ignorada", async () => {
    const { chamadas } = fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    worker?.responder({ tipo: "sinal", tensor: [1, 2, 3] });
    worker?.responder({ tipo: "pronto", extra: "<script>" });
    expect(screen.getByRole("status")).toHaveTextContent("Carregando o reconhecimento");
    expect(chamadas.some((c) => c.path === "/signs/classificar")).toBe(false);
  });

  it("aba oculta: a câmera para e o worker é encerrado", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const { track } = instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    expect(track.stop).toHaveBeenCalled();
    expect(worker?.terminate).toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("aba ficou oculta");
  });

  it("ao sair da tela, a câmera para", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const { track } = instalarCamera();
    const { unmount } = abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    unmount();
    expect(track.stop).toHaveBeenCalled();
    expect(WorkerFalso.ultimo?.terminate).toHaveBeenCalled();
  });

  it("câmera negada: mensagem e nada ligado", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    instalarCamera({ negar: true });
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Câmera bloqueada");
    });
    expect(WorkerFalso.ultimo).toBeNull();
  });

  it("Montar frase manda só os sinais e mostra a frase como texto", async () => {
    const { chamadas } = rotasComSinal("AZUL", { status: 200, body: { frase: "<i>Azul.</i>", glosa: "AZUL" } });
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    expect(await screen.findByText("<i>Azul.</i>")).toBeInTheDocument(); // texto, nunca HTML
    expect(screen.getByRole("heading", { level: 3, name: "Frase" })).toBeInTheDocument();
    const envio = chamadas.find((c) => c.path === "/translation/sentence");
    expect(envio?.init.method).toBe("POST");
    expect(typeof envio?.init.body).toBe("string");
    expect(JSON.parse(envio?.init.body as string)).toEqual({ tokens: ["AZUL"] });
    expect(headerDe(envio, "X-CSRF-Token")).toBe("csrf-1");
  });

  it("sem sinais reconhecidos o botão fica desligado", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    instalarCamera();
    abrir();
    expect(await screen.findByRole("button", { name: "Montar frase" })).toBeDisabled();
  });

  it("sinal fora do alfabeto de glosa não vai para a tradução", async () => {
    const { chamadas } = rotasComSinal("<b>AZUL</b>", { status: 200, body: { frase: "x", glosa: "x" } });
    await reconhecer("<b>AZUL</b>");
    expect(screen.getByRole("button", { name: "Montar frase" })).toBeDisabled();
    expect(chamadas.some((c) => c.path === "/translation/sentence")).toBe(false);
  });

  it.each([
    ["LLM fora do ar (503)", { status: 503, body: { detail: "Não foi possível montar a frase" } }, "Não deu para montar a frase"],
    ["teto atingido (429)", { status: 429, body: { detail: "Limite" }, headers: { "Retry-After": "60" } }, "Limite de frases atingido"],
    ["resposta fora do formato", { status: 200, body: { frase: 123, glosa: "AZUL" } }, "Não deu para montar a frase"],
  ])("%s: mostra a glosa, nunca uma frase inventada", async (_caso, resposta, aviso) => {
    rotasComSinal("AZUL", resposta);
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    expect(await screen.findByRole("heading", { level: 3, name: new RegExp(aviso) })).toBeInTheDocument();
    expect(screen.getByText("AZUL", { selector: "p" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 3, name: "Frase" })).toBeNull();
  });

  it("Limpar apaga os sinais e a frase", async () => {
    rotasComSinal("AZUL", { status: 200, body: { frase: "Azul.", glosa: "AZUL" } });
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findByText("Azul.");
    await userEvent.click(screen.getByRole("button", { name: "Limpar" }));
    expect(screen.queryByText("Azul.")).toBeNull();
    expect(screen.queryByText("AZUL", { selector: "li" })).toBeNull();
  });

  it("a frase não vai para o armazenamento do navegador", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    rotasComSinal("AZUL", { status: 200, body: { frase: "Azul.", glosa: "AZUL" } });
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findByText("Azul.");
    expect(setItem).not.toHaveBeenCalled();
  });
});
