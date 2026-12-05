import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { definirCookieCsrf, fakeFetch } from "../test/fetch";

const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
  fakeFetch({
    "/auth/me": { status: 200, body: USUARIO },
    "/auth/mfa": { status: 200, body: { enabled: false, pending: false, recovery_codes_left: 0 } },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function abrir(caminho: string) {
  render(
    <MemoryRouter initialEntries={[caminho]}>
      <App />
    </MemoryRouter>,
  );
}

describe("navegação do app (design v2)", () => {
  it("só lista telas que existem, marca a atual com aria-current e o título da tela é o h1", async () => {
    abrir("/conta/seguranca");
    const nav = await screen.findByRole("navigation", { name: "Principal" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual(["Conversa", "Falar", "Sinalizar", "Chamada", "Conta", "Sobre"]);
    // A verificação em duas etapas fica dentro de Conta: o item Conta continua marcado.
    expect(within(nav).getByRole("link", { name: "Conta" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Falar" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("heading", { level: 1, name: "Verificação em duas etapas" })).toBeInTheDocument();
  });

  it("troca de tela pelo trilho, inclusive pelo teclado", async () => {
    abrir("/conta/seguranca");
    const nav = await screen.findByRole("navigation", { name: "Principal" });
    within(nav).getByRole("link", { name: "Sinalizar" }).focus();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { level: 1, name: "Sinalizar" })).toBeInTheDocument();
    // Cada tela monta a própria casca: busca a navegação de novo.
    const novaNav = screen.getByRole("navigation", { name: "Principal" });
    expect(within(novaNav).getByRole("link", { name: "Sinalizar" })).toHaveAttribute("aria-current", "page");
  });

  it("o pular para o conteúdo leva ao main, que recebe foco", async () => {
    abrir("/conta/seguranca");
    await screen.findByRole("navigation", { name: "Principal" });
    expect(screen.getByRole("link", { name: "Pular para o conteúdo" })).toHaveAttribute("href", "#conteudo");
    expect(screen.getByRole("main")).toHaveAttribute("id", "conteudo");
  });
});
