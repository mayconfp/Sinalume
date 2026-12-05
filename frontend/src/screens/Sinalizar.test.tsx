import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { esquecerPesos } from "../api/sinais";
import { TAMANHO_PONTOS, TAMANHO_TENSOR } from "../signs/mensagens";
import { AudioContextFalso, instalarAudio, wavFalso } from "../test/audio";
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
      pontos: new Float32Array(TAMANHO_PONTOS).fill(Number.NaN), cabeca: nan().subarray(0, 3), recorte: nan(), tempos: Float32Array.of(20, 10, Number.NaN),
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
  worker.responder({ tipo: "pronto", delegado: "CPU" });
  processados(worker, 20, 600);
  worker.responder(SINAL);
  await screen.findByText(sinal, { selector: "li" });
}

function rotasComSinal(sinal: string, traducao: Parameters<typeof fakeFetch>[0][string], voz?: Parameters<typeof fakeFetch>[0][string]) {
  return fakeFetch({
    "/auth/me": { status: 200, body: USUARIO },
    "/signs/classificar": { status: 200, body: { sinal, candidatos: [{ sinal, probabilidade: 0.9 }] } },
    "/translation/sentence": traducao,
    ...(voz ? { "/tts/speak": voz } : {}),
  });
}

const VOZ_OK = { status: 200, bruto: wavFalso(), headers: { "Content-Type": "audio/wav" } };

function abrir() {
  return render(
    <MemoryRouter initialEntries={["/sinalizar"]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  resetClientForTests();
  esquecerPesos(); // os pesos ficam na memória da sessão: cada teste começa sem eles
  definirCookieCsrf("csrf-1");
  WorkerFalso.ultimo = null;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("tela Sinalizar", () => {
  it("mostra o aviso fixo da tradução automática, com o link para os Termos", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    abrir();
    await screen.findByRole("button", { name: "Ligar câmera" });
    const aviso = screen.getByText(/não substitui intérprete de Libras/).closest('[role="note"]');
    expect(aviso).not.toBeNull();
    expect(screen.getByRole("link", { name: "Saiba mais" })).toHaveAttribute("href", "/termos#traducao-automatica");
  });

  it("a câmera só é pedida no clique, sem áudio", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const { getUserMedia } = instalarCamera();
    abrir();
    const botao = await screen.findByRole("button", { name: "Ligar câmera" });
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(WorkerFalso.ultimo).toBeNull();
    await userEvent.click(botao);
    expect(getUserMedia).toHaveBeenCalledWith(expect.objectContaining({ audio: false }));
    expect(WorkerFalso.ultimo?.enviadas).toEqual([{ tipo: "iniciar" }, { tipo: "servidor", usar: true }]);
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
    worker.responder({ tipo: "pronto", delegado: "CPU" });
    expect(screen.getByRole("status")).toHaveTextContent("Câmera ligada");
    processados(worker, 20, 600); // ~33 quadros por segundo
    worker.responder(SINAL);
    // Texto puro: o HTML da resposta aparece escrito, nunca interpretado
    expect(await screen.findByText("<b>AZUL</b>")).toBeInTheDocument();
    const envio = chamadas.find((c) => c.path === "/signs/classificar");
    expect(envio?.init.method).toBe("POST");
    expect(headerDe(envio, "Content-Type")).toBe("application/octet-stream");
    expect(headerDe(envio, "X-CSRF-Token")).toBe("csrf-1");
    // Sem os pesos (404 aqui), nada de classificar no aparelho: o worker não recebe pesos
    expect(worker.enviadas.some((m) => (m as { tipo?: string }).tipo === "pesos")).toBe(false);
  });

  it("com os pesos no aparelho, o sinal é classificado no worker: nada vai à API, e o palpite aparece e some", async () => {
    const sgw1 = new Uint8Array([0x53, 0x47, 0x57, 0x31, 1, 0, 3, 0]).buffer;
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/pesos": { status: 200, bruto: sgw1, headers: { "Content-Type": "application/octet-stream" } },
    });
    instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto", delegado: "GPU" });
    await waitFor(() => {
      expect(worker.enviadas).toContainEqual({ tipo: "pesos", dados: expect.any(ArrayBuffer) as unknown });
    });
    expect(chamadas.find((c) => c.path === "/signs/pesos")?.init.method ?? "GET").toBe("GET");
    worker.responder({ tipo: "classificador", pronto: true });
    processados(worker, 20, 600);
    worker.responder({ tipo: "palpite", sinal: "<b>AZUL</b>" });
    expect(screen.getByText("<b>AZUL</b>?")).toBeInTheDocument(); // texto, nunca HTML
    expect(screen.queryByText("<b>AZUL</b>", { selector: "li" })).toBeNull(); // o palpite não entra na lista
    worker.responder({
      tipo: "classificado",
      sinal: "AZUL",
      candidatos: [{ sinal: "AZUL", probabilidade: 0.9 }],
      quadros: 40,
      duracaoMs: 1300,
      ms: 12,
    });
    expect(await screen.findByText("AZUL", { selector: "li" })).toBeInTheDocument();
    expect(screen.queryByText("<b>AZUL</b>?")).toBeNull();
    processados(worker, 20, 600, 5_000);
    expect(screen.getByText("no aparelho (12 ms)")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/signs/classificar")).toBe(false);
  });

  it("pesos recusados pelo worker: os sinais seguem para o servidor", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/classificar": { status: 200, body: { sinal: "CASA", candidatos: [{ sinal: "CASA", probabilidade: 0.9 }] } },
    });
    instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto", delegado: "CPU" });
    worker.responder({ tipo: "classificador", pronto: false });
    processados(worker, 20, 600);
    worker.responder(SINAL);
    expect(await screen.findByText("CASA", { selector: "li" })).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/signs/classificar")).toBe(true);
    processados(worker, 20, 600, 5_000);
    expect(screen.getByText("no servidor")).toBeInTheDocument();
  });

  it("aparelho lento: o sinal não é enviado, a tela avisa e diz que o sinal foi ignorado", async () => {
    const { chamadas } = fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto", delegado: "CPU" });
    processados(worker, 2, 2_000); // 1 quadro por segundo
    worker.responder(SINAL);
    processados(worker, 2, 2_000, 10_000); // o painel mostra o último sinal na próxima medida
    expect(screen.getByRole("status")).toHaveTextContent("Aparelho lento agora: reconhecimento pausado");
    expect(screen.getByText("Sinal ignorado: o aparelho está lento para reconhecer.")).toBeInTheDocument();
    expect(screen.getByText("40 quadros em 1.3 s")).toBeInTheDocument();
    // Tempo de cada modelo e onde o MediaPipe roda, no painel de diagnóstico
    expect(screen.getByText("mãos 20 ms, corpo 10 ms, rosto —")).toBeInTheDocument();
    expect(screen.getByText("CPU")).toBeInTheDocument();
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

  it("com a voz ligada (padrão), a frase é lida: só o texto vai para a voz e o som toca", async () => {
    instalarAudio();
    const { chamadas } = rotasComSinal("AZUL", { status: 200, body: { frase: "Azul.", glosa: "AZUL" } }, VOZ_OK);
    await reconhecer("AZUL");
    expect(screen.getByRole("checkbox", { name: "Voz da frase" })).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await waitFor(() => {
      expect(AudioContextFalso.ultimo?.fontes[0]?.start).toHaveBeenCalled();
    });
    const envio = chamadas.find((c) => c.path === "/tts/speak");
    expect(JSON.parse(envio?.init.body as string)).toEqual({ texto: "Azul." });
    expect(AudioContextFalso.ultimo?.resume).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Parar a voz" })).toBeInTheDocument();
  });

  it("com a voz desligada, a frase não é lida; Ouvir de novo lê uma vez", async () => {
    instalarAudio();
    const { chamadas } = rotasComSinal("AZUL", { status: 200, body: { frase: "Azul.", glosa: "AZUL" } }, VOZ_OK);
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("checkbox", { name: "Voz da frase" }));
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findByText("Azul.");
    expect(chamadas.some((c) => c.path === "/tts/speak")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Ouvir de novo" }));
    await waitFor(() => {
      expect(chamadas.filter((c) => c.path === "/tts/speak")).toHaveLength(1);
    });
  });

  it("a glosa (quando o LLM falha) não vira voz", async () => {
    instalarAudio();
    const { chamadas } = rotasComSinal("AZUL", { status: 503, body: { detail: "x" } }, VOZ_OK);
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findByText("AZUL", { selector: "p" });
    expect(chamadas.some((c) => c.path === "/tts/speak")).toBe(false);
    expect(screen.queryByRole("button", { name: "Ouvir de novo" })).toBeNull();
  });

  it("voz que não chega como WAV não toca e avisa, com a frase na tela", async () => {
    instalarAudio();
    rotasComSinal("AZUL", { status: 200, body: { frase: "Azul.", glosa: "AZUL" } }, { status: 200, body: { audio: "x" } });
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    expect(await screen.findByText("Não deu para tocar a voz. A frase continua na tela.")).toBeInTheDocument();
    expect(AudioContextFalso.ultimo?.decodeAudioData).not.toHaveBeenCalled();
    expect(screen.getByText("Azul.")).toBeInTheDocument();
  });

  it("sair da tela para a voz e fecha o áudio", async () => {
    instalarAudio();
    rotasComSinal("AZUL", { status: 200, body: { frase: "Azul.", glosa: "AZUL" } }, VOZ_OK);
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findByRole("button", { name: "Parar a voz" });
    cleanup();
    expect(AudioContextFalso.ultimo?.fontes[0]?.stop).toHaveBeenCalled();
    expect(AudioContextFalso.ultimo?.close).toHaveBeenCalled();
  });

  it("a frase não vai para o armazenamento do navegador", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    rotasComSinal("AZUL", { status: 200, body: { frase: "Azul.", glosa: "AZUL" } });
    await reconhecer("AZUL");
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await screen.findByText("Azul.");
    expect(setItem).not.toHaveBeenCalled();
  });

  it("aparelho lento: sem selo sobre a câmera, o painel mostra a extração no servidor, e a escolha vale na hora", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    instalarCamera();
    abrir();
    const escolha = await screen.findByRole("checkbox", { name: "Usar o servidor quando o aparelho estiver lento" });
    expect(escolha).toBeChecked(); // ligada por padrão, sem pedido a cada vez
    expect(screen.getByText(/processada no nosso servidor só na memória/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto", delegado: "GPU" });
    worker.responder({ tipo: "modo", extracao: "servidor", classificacao: "aparelho", idaEVoltaMs: 120, preparoMs: 15 });
    expect(screen.queryByText(/Processando no servidor/)).toBeNull();
    await userEvent.click(escolha);
    expect(worker.enviadas).toContainEqual({ tipo: "servidor", usar: false });
    // Religar a câmera mantém a escolha (memória desta tela)
    await userEvent.click(screen.getByRole("button", { name: "Desligar câmera" }));
    await userEvent.click(screen.getByRole("button", { name: "Ligar câmera" }));
    expect(WorkerFalso.ultimo?.enviadas).toContainEqual({ tipo: "servidor", usar: false });
  });

  it.each([
    [200, true],
    [401, false],
  ])("o canal do servidor pede sessão nova: a página renova (%i) e avisa o worker", async (status, ok) => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/refresh": { status, body: status === 200 ? USUARIO : { detail: "Não autenticado" } },
    });
    instalarCamera();
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto", delegado: "GPU" });
    worker.responder({ tipo: "renovar" });
    await waitFor(() => {
      expect(worker.enviadas).toContainEqual({ tipo: "renovado", ok });
    });
    expect(chamadas.filter((c) => c.path === "/auth/refresh")).toHaveLength(1);
  });

  it("os pesos do classificador são baixados uma vez por sessão, não a cada câmera", async () => {
    const sgw1 = Uint8Array.of(0x53, 0x47, 0x57, 0x31, 1, 0, 0, 0).buffer;
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/pesos": { status: 200, bruto: sgw1, headers: { "Content-Type": "application/octet-stream" } },
    });
    instalarCamera();
    abrir();
    for (let vez = 0; vez < 2; vez++) {
      await userEvent.click(await screen.findByRole("button", { name: "Ligar câmera" }));
      const worker = WorkerFalso.ultimo;
      if (worker === null) throw new Error("worker não criado");
      worker.responder({ tipo: "pronto", delegado: "GPU" });
      await waitFor(() => {
        expect(worker.enviadas.some((m) => typeof m === "object" && m !== null && "tipo" in m && m.tipo === "pesos")).toBe(true);
      });
      await userEvent.click(screen.getByRole("button", { name: "Desligar câmera" }));
    }
    expect(chamadas.filter((c) => c.path === "/signs/pesos")).toHaveLength(1);
  });
});
