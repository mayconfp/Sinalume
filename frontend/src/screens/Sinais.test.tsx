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
const VOCABULARIO = {
  sinais: [
    { nome: "AMOR", avatar: ["AMOR"] },
    { nome: "BOM-DIA", avatar: ["BOM", "DIA"] },
    { nome: "SEM_AVATAR", avatar: null },
  ],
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

async function abrir(caminho = "/sinais") {
  const escutar = vi.spyOn(window, "addEventListener");
  render(
    <MemoryRouter initialEntries={[caminho]}>
      <App />
    </MemoryRouter>,
  );
  const iframe = await screen.findByTitle<HTMLIFrameElement>("Avatar sinalizando em Libras");
  await waitFor(() => {
    expect(escutar).toHaveBeenCalledWith("message", expect.any(Function));
  });
  escutar.mockRestore();
  const postMessage = vi.spyOn(iframe.contentWindow as Window, "postMessage");
  act(() => {
    window.dispatchEvent(new MessageEvent("message", { data: { tipo: "pronto" }, origin: PLAYER, source: iframe.contentWindow }));
  });
  return { iframe, postMessage };
}

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
  definirOrigemDoPlayer(PLAYER);
  instalarMidia();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  definirOrigemDoPlayer(null);
});

describe("tela Sinais que eu reconheço", () => {
  it("lista os sinais e mostra no avatar a glosa do servidor", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO }, "/signs/vocabulario": { status: 200, body: VOCABULARIO } });
    const { postMessage } = await abrir();
    const bomDia = await screen.findByRole("button", { name: "BOM-DIA" });
    await userEvent.click(bomDia);
    expect(postMessage).toHaveBeenCalledWith({ tipo: "glosa", texto: "BOM DIA" }, PLAYER);
    // Sem forma no avatar: sem botão, com o motivo.
    expect(screen.queryByRole("button", { name: /SEM_AVATAR/ })).toBeNull();
    expect(screen.getByText("sem animação no avatar")).toBeInTheDocument();
  });

  it("resposta do vocabulário fora do formato não vira botão", async () => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/vocabulario": { status: 200, body: { sinais: [{ nome: "X", avatar: ["<script>"] }] } },
    });
    const { postMessage } = await abrir();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "X" })).toBeNull();
    expect(postMessage).not.toHaveBeenCalled();
  });

  it("pergunta ao assistente: manda só a pergunta, mostra a resposta como texto e os sinais conferidos", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/vocabulario": { status: 200, body: VOCABULARIO },
      "/assistente/perguntar": {
        status: 200,
        body: {
          resposta: "Assim: <script>alert(1)</script>",
          sinais: [
            { nome: "AMOR", avatar: ["AMOR"], reconhecido: true },
            { nome: "CASA", avatar: ["CASA"], reconhecido: false },
          ],
        },
      },
    });
    const { postMessage } = await abrir();
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    await userEvent.type(screen.getByLabelText("Sua pergunta"), "Como faço amor?");
    await userEvent.click(screen.getByRole("button", { name: "Perguntar" }));

    expect(await screen.findByText("Assim: <script>alert(1)</script>")).toBeInTheDocument();
    expect(document.querySelector("script")).toBeNull();
    const pedido = chamadas.find((c) => c.path === "/assistente/perguntar");
    expect(typeof pedido?.init.body).toBe("string");
    expect(JSON.parse(pedido?.init.body as string)).toEqual({ pergunta: "Como faço amor?" });
    expect(new Headers(pedido?.init.headers).get("X-CSRF-Token")).toBe("csrf-1");

    expect(screen.getByText("a câmera reconhece")).toBeInTheDocument();
    expect(screen.getByText("só no avatar")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ver CASA" }));
    expect(postMessage).toHaveBeenCalledWith({ tipo: "glosa", texto: "CASA" }, PLAYER);
    // Nada da conversa com o assistente vai para o armazenamento do navegador.
    expect(setItem).not.toHaveBeenCalled();
  });

  it("pergunta vazia não é enviada; Enter envia", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/vocabulario": { status: 200, body: VOCABULARIO },
      "/assistente/perguntar": { status: 200, body: { resposta: "Oi.", sinais: [] } },
    });
    await abrir();
    await userEvent.click(screen.getByRole("button", { name: "Perguntar" }));
    expect(chamadas.some((c) => c.path === "/assistente/perguntar")).toBe(false);
    await userEvent.type(screen.getByLabelText("Sua pergunta"), "   ");
    await userEvent.keyboard("{Enter}");
    expect(chamadas.some((c) => c.path === "/assistente/perguntar")).toBe(false);
    await userEvent.type(screen.getByLabelText("Sua pergunta"), "oi{Enter}");
    expect(await screen.findByText("Oi.")).toBeInTheDocument();
    expect(screen.getByLabelText("Sua pergunta")).toHaveAttribute("maxlength", "500");
  });

  it.each([
    [400, "Não envie dados pessoais"],
    [503, "O assistente não conseguiu responder agora"],
  ])("erro %i vira mensagem do app, nunca o texto do servidor", async (status, esperado) => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/vocabulario": { status: 200, body: VOCABULARIO },
      "/assistente/perguntar": { status, body: { detail: "detalhe interno <b>x</b>" } },
    });
    await abrir();
    await userEvent.type(screen.getByLabelText("Sua pergunta"), "oi{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(esperado);
    expect(screen.queryByText(/detalhe interno/)).toBeNull();
  });

  it("resposta do assistente fora do formato é recusada", async () => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/signs/vocabulario": { status: 200, body: VOCABULARIO },
      "/assistente/perguntar": {
        status: 200,
        body: { resposta: "Oi.", sinais: [{ nome: "X", avatar: ["javascript:alert(1)"], reconhecido: true }] },
      },
    });
    await abrir();
    await userEvent.type(screen.getByLabelText("Sua pergunta"), "oi{Enter}");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText("Oi.")).toBeNull();
  });
});

describe("atalho para o guia", () => {
  it("a tela Sinalizar leva ao guia", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    render(
      <MemoryRouter initialEntries={["/sinalizar"]}>
        <App />
      </MemoryRouter>,
    );
    expect(await screen.findByRole("link", { name: "Quais sinais posso fazer?" })).toHaveAttribute("href", "/sinais");
  });
});
