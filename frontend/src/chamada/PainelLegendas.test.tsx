import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { codificarLegenda, decodificarLegenda, MAX_BYTES_LEGENDA, TOPICO_LEGENDA } from "../api/legenda";
import { definirCookieCsrf, fakeFetch } from "../test/fetch";
import { instalarLiveKit, RoomEvent, RoomFalsa } from "../test/livekit";
import { MediaStreamFalso } from "../test/mediastream";
import { MediaRecorderFalso } from "../test/midia";
import { TAMANHO_PONTOS, TAMANHO_TENSOR } from "../signs/mensagens";

vi.mock("livekit-client", async () => (await import("../test/livekit")).livekitFalso);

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

/** O worker fica pronto, processa quadros por 600 ms e manda um sinal (como em Sinalizar.test). */
function sinalDoWorker(worker: WorkerFalso) {
  worker.responder({ tipo: "pronto", delegado: "CPU" });
  let agora = 1_000;
  const relogio = vi.spyOn(performance, "now").mockImplementation(() => agora);
  const nan = () => Float32Array.of(Number.NaN, Number.NaN, Number.NaN, Number.NaN);
  for (let i = 0; i <= 20; i++) {
    agora = 1_000 + i * 30;
    worker.responder({
      tipo: "processado", maos: true, corpo: true, bracos: true, rosto: false,
      pontos: new Float32Array(TAMANHO_PONTOS).fill(Number.NaN), cabeca: nan().subarray(0, 3), recorte: nan(), tempos: Float32Array.of(20, 10, Number.NaN),
    });
  }
  relogio.mockRestore();
  worker.responder({ tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR), quadros: 40, duracaoMs: 1300 });
}

vi.mock("../signs/trustedWorker", () => ({ criarWorker: () => new WorkerFalso() }));

const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};
const ID = "11111111-1111-4111-8111-111111111111";
const CHAMADA = { id: ID, role: "host", expires_at: "x", ended: false, has_guest: true, other_present: true };

function rotas(extra: Parameters<typeof fakeFetch>[0] = {}) {
  return fakeFetch({
    "/auth/me": { status: 200, body: USUARIO },
    [`/rooms/${ID}`]: { status: 200, body: CHAMADA },
    [`/rooms/${ID}/token`]: { status: 200, body: { url: "wss://lk.sinalume.test", token: "x".repeat(40) } },
    ...extra,
  });
}

async function naSala() {
  render(
    <MemoryRouter initialEntries={[`/chamada?c=${ID}`]}>
      <App />
    </MemoryRouter>,
  );
  await userEvent.click(await screen.findByRole("button", { name: "Entrar na sala" }));
  await screen.findByRole("heading", { name: "Legendas" });
  const sala = RoomFalsa.ultima;
  if (sala === null) throw new Error("sala não criada");
  return sala;
}

function receber(sala: RoomFalsa, dados: Uint8Array, participante: unknown = { identity: "outro" }, topico = TOPICO_LEGENDA) {
  act(() => {
    sala.emitir(RoomEvent.DataReceived, dados, participante, 0, topico);
  });
}

/** A lista do painel (aria-live): a legenda também aparece sobre o vídeo, fora da árvore de acessibilidade. */
function lista() {
  return within(screen.getByRole("list", { name: "Legendas da conversa" }));
}

function bytes(valor: unknown): Uint8Array {
  return new TextEncoder().encode(JSON.stringify(valor));
}

let getUserMedia: ReturnType<typeof vi.fn>;

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
  instalarLiveKit();
  WorkerFalso.ultimo = null;
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
  vi.stubGlobal("MediaStream", MediaStreamFalso);
  vi.stubGlobal("MediaRecorder", MediaRecorderFalso);
  vi.stubGlobal("Worker", WorkerFalso);
  vi.stubGlobal("createImageBitmap", vi.fn(() => Promise.reject(new Error("sem quadros"))));
  getUserMedia = vi.fn(() => Promise.reject(new Error("não deveria pedir")));
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("formato da legenda", () => {
  it("ida e volta, com tópico próprio", () => {
    const dados = codificarLegenda("fala", "  bom dia  ");
    expect(dados).not.toBeNull();
    expect(decodificarLegenda(dados ?? new Uint8Array(), TOPICO_LEGENDA)).toEqual({ v: 1, tipo: "fala", texto: "bom dia" });
    expect(decodificarLegenda(dados ?? new Uint8Array(), "outro-topico")).toBeNull();
  });

  it("texto longo é cortado e vazio não é enviado", () => {
    const dados = codificarLegenda("fala", "a".repeat(5000));
    expect(dados?.byteLength).toBeLessThanOrEqual(MAX_BYTES_LEGENDA);
    expect(codificarLegenda("fala", "   ")).toBeNull();
  });

  it.each([
    ["campo extra", { v: 1, tipo: "fala", texto: "oi", html: "<b>" }],
    ["tipo desconhecido", { v: 1, tipo: "comando", texto: "oi" }],
    ["versão errada", { v: 2, tipo: "fala", texto: "oi" }],
    ["texto vazio", { v: 1, tipo: "fala", texto: " " }],
    ["texto não string", { v: 1, tipo: "fala", texto: { a: 1 } }],
  ])("recusa %s", (_nome, valor) => {
    expect(decodificarLegenda(bytes(valor), TOPICO_LEGENDA)).toBeNull();
  });

  it("recusa bytes inválidos e mensagens grandes", () => {
    expect(decodificarLegenda(Uint8Array.of(0xff, 0xfe), TOPICO_LEGENDA)).toBeNull();
    expect(decodificarLegenda(new Uint8Array(MAX_BYTES_LEGENDA + 1), TOPICO_LEGENDA)).toBeNull();
  });
});

describe("legendas na chamada", () => {
  it("mostra o aviso fixo da tradução automática, com o link para os Termos", async () => {
    rotas();
    await naSala();
    const aviso = screen.getByText(/não substitui intérprete de Libras/).closest('[role="note"]');
    expect(aviso).not.toBeNull();
    expect(screen.getByRole("link", { name: "Saiba mais" })).toHaveAttribute("href", "/termos#traducao-automatica");
  });

  it("legenda do outro lado aparece como texto, sem interpretar HTML", async () => {
    rotas();
    const sala = await naSala();
    receber(sala, bytes({ v: 1, tipo: "fala", texto: "<img src=x onerror=alert(1)> oi" }));
    expect(await lista().findByText("<img src=x onerror=alert(1)> oi")).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
    expect(screen.getByText(/Outra pessoa · Fala/)).toBeInTheDocument();
  });

  it("ignora dados sem participante, do próprio aparelho, de outro tópico ou malformados", async () => {
    rotas();
    const sala = await naSala();
    const valida = bytes({ v: 1, tipo: "fala", texto: "não deveria aparecer" });
    // Sem participante (dado do servidor); emitido direto, porque `undefined` cairia no padrão do helper.
    act(() => {
      sala.emitir(RoomEvent.DataReceived, valida, undefined, 0, TOPICO_LEGENDA);
    });
    receber(sala, valida, { identity: "eu" });
    receber(sala, valida, { identity: "outro" }, "outro-topico");
    receber(sala, bytes({ v: 1, tipo: "fala" }));
    expect(screen.queryByText("não deveria aparecer")).not.toBeInTheDocument();
    expect(screen.getByText("As legendas dos dois lados aparecem aqui.")).toBeInTheDocument();
  });

  it("legendar a fala grava uma cópia do microfone da chamada e manda a transcrição", async () => {
    const { chamadas } = rotas({ "/speech/transcribe": { status: 200, body: { texto: "bom dia", duracao_segundos: 2 } } });
    const sala = await naSala();
    const agora = vi.spyOn(Date, "now");
    agora.mockReturnValue(1_000);
    await userEvent.click(screen.getByRole("button", { name: "Legendar minha fala" }));
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(sala.localParticipant.microfone.clone).toHaveBeenCalledTimes(1);
    agora.mockReturnValue(3_000);
    await userEvent.click(screen.getByRole("button", { name: "Enviar legenda" }));
    await waitFor(() => {
      expect(sala.localParticipant.publicadas).toHaveLength(1);
    });
    const enviada = sala.localParticipant.publicadas[0];
    expect(enviada?.opcoes).toEqual({ reliable: true, topic: TOPICO_LEGENDA });
    expect(decodificarLegenda(enviada?.dados ?? new Uint8Array(), TOPICO_LEGENDA)).toEqual({ v: 1, tipo: "fala", texto: "bom dia" });
    expect(await lista().findByText("bom dia")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/speech/transcribe")).toBe(true);
    // A cópia é parada; o microfone da chamada continua.
    expect(sala.localParticipant.microfone.clones[0]?.stop).toHaveBeenCalled();
    expect(sala.localParticipant.microfone.stop).not.toHaveBeenCalled();
  });

  it("com o microfone da chamada desligado, pede para ligar em vez de abrir outro", async () => {
    rotas();
    const sala = await naSala();
    await userEvent.click(screen.getByRole("button", { name: "Microfone", pressed: true }));
    await userEvent.click(screen.getByRole("button", { name: "Legendar minha fala" }));
    expect(await screen.findByText("Ligue o microfone da chamada para legendar sua fala.")).toBeInTheDocument();
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(sala.localParticipant.publishData).not.toHaveBeenCalled();
  });

  it("reconhecer sinais usa uma cópia da câmera da chamada e para ao desligar", async () => {
    rotas();
    const sala = await naSala();
    await userEvent.click(screen.getByRole("button", { name: "Reconhecer meus sinais" }));
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(sala.localParticipant.camera.clone).toHaveBeenCalledTimes(1);
    expect(WorkerFalso.ultimo?.enviadas).toEqual([{ tipo: "iniciar" }, { tipo: "servidor", usar: true }]);
    await userEvent.click(screen.getByRole("button", { name: "Parar de reconhecer" }));
    expect(sala.localParticipant.camera.clones[0]?.stop).toHaveBeenCalled();
    expect(sala.localParticipant.camera.stop).not.toHaveBeenCalled();
  });

  it("cada sinal reconhecido vai ao outro lado; se o LLM falhar, Montar frase manda a glosa", async () => {
    rotas({
      "/signs/classificar": { status: 200, body: { sinal: "CAFE", candidatos: [{ sinal: "CAFE", probabilidade: 0.9 }] } },
      "/translation/sentence": { status: 503, body: { detail: { code: "indisponivel", message: "x" } } },
    });
    const sala = await naSala();
    await userEvent.click(screen.getByRole("button", { name: "Reconhecer meus sinais" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    sinalDoWorker(worker);
    await waitFor(() => {
      expect(sala.localParticipant.publicadas).toHaveLength(1);
    });
    const lidas = () => sala.localParticipant.publicadas.map((p) => decodificarLegenda(p.dados, TOPICO_LEGENDA));
    expect(lidas()[0]).toEqual({ v: 1, tipo: "sinal", texto: "CAFE" });
    await userEvent.click(screen.getByRole("button", { name: "Montar frase" }));
    await waitFor(() => {
      expect(sala.localParticipant.publicadas).toHaveLength(2);
    });
    expect(lidas()[1]).toEqual({ v: 1, tipo: "glosa", texto: "CAFE" });
    expect(await screen.findByText("Não deu para montar a frase. Foram enviados os sinais.")).toBeInTheDocument();
  });

  it("o palpite aparece só aqui: só o sinal final vai ao outro lado", async () => {
    rotas();
    const sala = await naSala();
    await userEvent.click(screen.getByRole("button", { name: "Reconhecer meus sinais" }));
    const worker = WorkerFalso.ultimo;
    if (worker === null) throw new Error("worker não criado");
    worker.responder({ tipo: "pronto", delegado: "CPU" });
    let agora = 1_000;
    const relogio = vi.spyOn(performance, "now").mockImplementation(() => agora);
    const nan = () => Float32Array.of(Number.NaN, Number.NaN, Number.NaN, Number.NaN);
    for (let i = 0; i <= 20; i++) {
      agora = 1_000 + i * 30;
      worker.responder({
        tipo: "processado", maos: true, corpo: true, bracos: true, rosto: false,
        pontos: new Float32Array(TAMANHO_PONTOS).fill(Number.NaN), cabeca: nan().subarray(0, 3), recorte: nan(), tempos: Float32Array.of(20, 10, Number.NaN),
      });
    }
    relogio.mockRestore();
    worker.responder({ tipo: "palpite", sinal: "CAFE" });
    expect(screen.getByText("CAFE?")).toBeInTheDocument();
    expect(sala.localParticipant.publicadas).toHaveLength(0);
    worker.responder({
      tipo: "classificado", sinal: "CAFE", candidatos: [{ sinal: "CAFE", probabilidade: 0.9 }], quadros: 40, duracaoMs: 1300, ms: 9,
    });
    await waitFor(() => {
      expect(sala.localParticipant.publicadas).toHaveLength(1);
    });
    expect(decodificarLegenda(sala.localParticipant.publicadas[0]?.dados ?? new Uint8Array(), TOPICO_LEGENDA)).toEqual({
      v: 1,
      tipo: "sinal",
      texto: "CAFE",
    });
    expect(screen.queryByText("CAFE?")).toBeNull();
  });

  it("nada das legendas vai para o storage", async () => {
    rotas();
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const sala = await naSala();
    receber(sala, bytes({ v: 1, tipo: "frase", texto: "Eu gosto de café." }));
    await lista().findByText("Eu gosto de café.");
    expect(setItem).not.toHaveBeenCalled();
  });
});
