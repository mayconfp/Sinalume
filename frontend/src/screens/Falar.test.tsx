import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { definirCookieCsrf, fakeFetch } from "../test/fetch";
import { instalarMidia } from "../test/midia";

const PLAYER = "http://127.0.0.1:8001";
const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};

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

async function abrirFalar() {
  const escutar = vi.spyOn(window, "addEventListener");
  render(
    <MemoryRouter initialEntries={["/falar"]}>
      <App />
    </MemoryRouter>,
  );
  const iframe = await screen.findByTitle("Avatar sinalizando em Libras");
  // O app só escuta o player depois do efeito; uma mensagem antes disso se perderia (teste instável).
  await waitFor(() => {
    expect(escutar).toHaveBeenCalledWith("message", expect.any(Function));
  });
  escutar.mockRestore();
  return iframe;
}

/** Mensagem como se viesse do player (origem e janela do iframe). */
function doPlayer(iframe: HTMLElement, data: unknown, origin = PLAYER) {
  const source = (iframe as HTMLIFrameElement).contentWindow;
  act(() => {
    window.dispatchEvent(new MessageEvent("message", { data, origin, source }));
  });
}

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
  definirOrigemDoPlayer(PLAYER);
  instalarMidia();
});

afterEach(() => {
  vi.unstubAllGlobals();
  definirOrigemDoPlayer(null);
});

describe("tela Falar", () => {
  it("mostra o aviso fixo da tradução automática, com o link para os Termos", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    await abrirFalar();
    const aviso = screen.getByText(/não substitui intérprete de Libras/).closest('[role="note"]');
    expect(aviso).not.toBeNull();
    expect(screen.getByRole("link", { name: "Saiba mais" })).toHaveAttribute("href", "/termos#traducao-automatica");
  });

  it("iframe do player isolado: sandbox, sem permissões, sem referrer e na origem configurada", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const iframe = await abrirFalar();
    expect(iframe).toHaveAttribute("src", `${PLAYER}/`);
    expect(iframe).toHaveAttribute("sandbox", "allow-scripts allow-same-origin");
    expect(iframe).toHaveAttribute("allow", "");
    expect(iframe).toHaveAttribute("referrerpolicy", "no-referrer");
  });

  it("não cria o iframe se a origem do player for a mesma do app", async () => {
    definirOrigemDoPlayer(window.location.origin);
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    render(
      <MemoryRouter initialEntries={["/falar"]}>
        <App />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/avatar não está disponível/)).toBeInTheDocument();
    expect(screen.queryByTitle("Avatar sinalizando em Libras")).toBeNull();
  });

  it("Gravar fica bloqueado até o avatar ficar pronto; mensagem de outra origem não libera", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    const iframe = await abrirFalar();
    expect(screen.getByRole("button", { name: "Gravar" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("status")).toHaveTextContent("Carregando o avatar");
    doPlayer(iframe, { tipo: "pronto" }, "https://evil.example");
    expect(screen.getByRole("button", { name: "Gravar" })).toHaveAttribute("aria-disabled", "true");
    doPlayer(iframe, { tipo: "pronto" });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Gravar" })).not.toHaveAttribute("aria-disabled");
    });
    expect(screen.getByRole("status")).toHaveTextContent("Toque em Gravar e fale");
  });

  it("grava, mostra a transcrição como texto (com <script>) e manda a glosa ao player", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/speech/gloss": {
        status: 200,
        body: {
          texto: '<script>window.xss=1</script><img src=x onerror="window.xss=2">',
          glosa: "EU IR [PONTO]",
          tokens: ["EU", "IR", "[PONTO]"],
          modo: "regras",
          duracao_segundos: 2,
        },
      },
    });
    const iframe = (await abrirFalar()) as HTMLIFrameElement;
    const postMessage = vi.spyOn(iframe.contentWindow as Window, "postMessage");
    doPlayer(iframe, { tipo: "pronto" });
    const usuario = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await usuario.click(screen.getByRole("button", { name: "Gravar" }));
    expect(await screen.findByText(/Gravando 0:00 de 0:30/)).toBeInTheDocument();
    vi.setSystemTime(Date.now() + 2000);
    await usuario.click(await screen.findByRole("button", { name: "Parar" }));
    expect(await screen.findByText('<script>window.xss=1</script><img src=x onerror="window.xss=2">')).toBeInTheDocument();
    expect(document.querySelector("img[src='x']")).toBeNull();
    expect((window as unknown as { xss?: number }).xss).toBeUndefined();
    expect(screen.getByText("EU")).toBeInTheDocument();
    expect(postMessage).toHaveBeenCalledWith({ tipo: "glosa", texto: "EU IR [PONTO]" }, PLAYER);
    vi.useRealTimers();
  });

  it("glosa com caractere fora do alfabeto é recusada e não chega ao player", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/speech/gloss": {
        status: 200,
        body: { texto: "oi", glosa: "<b>", tokens: ["<b>"], modo: "regras", duracao_segundos: 1 },
      },
    });
    const iframe = (await abrirFalar()) as HTMLIFrameElement;
    const postMessage = vi.spyOn(iframe.contentWindow as Window, "postMessage");
    doPlayer(iframe, { tipo: "pronto" });
    const usuario = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await usuario.click(screen.getByRole("button", { name: "Gravar" }));
    vi.setSystemTime(Date.now() + 2000);
    await usuario.click(await screen.findByRole("button", { name: "Parar" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Algo deu errado no servidor");
    expect(postMessage).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("sem fala: avisa e não manda nada ao player", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/speech/gloss": { status: 200, body: { texto: "", glosa: "", tokens: [], modo: "regras", duracao_segundos: 3 } },
    });
    const iframe = (await abrirFalar()) as HTMLIFrameElement;
    const postMessage = vi.spyOn(iframe.contentWindow as Window, "postMessage");
    doPlayer(iframe, { tipo: "pronto" });
    const usuario = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await usuario.click(screen.getByRole("button", { name: "Gravar" }));
    vi.setSystemTime(Date.now() + 2000);
    await usuario.click(await screen.findByRole("button", { name: "Parar" }));
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Não ouvimos fala.");
    });
    expect(postMessage).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("sair limpa a sessão e volta para Entrar", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO }, "/auth/logout": { status: 200, body: { detail: "ok" } } });
    await abrirFalar();
    await userEvent.click(screen.getByRole("button", { name: "Sair" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Entrar" })).toBeInTheDocument();
  });
});
