import { render, screen, within } from "@testing-library/react";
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

function abrir() {
  render(
    <MemoryRouter initialEntries={["/sobre"]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  resetClientForTests();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("tela Sobre", () => {
  it("logado: fica dentro do app, marcada no menu, com os termos e os créditos", async () => {
    definirCookieCsrf("csrf-1");
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    abrir();
    const nav = await screen.findByRole("navigation", { name: "Principal" });
    expect(within(nav).getByRole("link", { name: "Sobre" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { level: 1, name: "Sobre o Sinalume" })).toBeInTheDocument();
    const documentos = screen.getByRole("navigation", { name: "Documentos" });
    expect(within(documentos).getByRole("link", { name: "Termos de uso" })).toHaveAttribute("href", "/termos");
    expect(within(documentos).getByRole("link", { name: "Créditos e licenças" })).toHaveAttribute("href", "/creditos");
    expect(screen.getByText(/VLibras \(LAViD\/UFPB\), licença GPL-3.0/)).toBeInTheDocument();
  });

  it("sem conta: abre como página pública, sem o menu do app", async () => {
    definirCookieCsrf(null);
    fakeFetch({ "/auth/me": { status: 401 } });
    abrir();
    expect(await screen.findByRole("heading", { level: 1, name: "Sobre o Sinalume" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Principal" })).toBeNull();
  });
});
