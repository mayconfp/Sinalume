import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";
import { resetClientForTests } from "./api/client";
import { ROTAS } from "./routes";
import { fakeFetch } from "./test/fetch";

beforeEach(() => {
  resetClientForTests();
  fakeFetch({ "/auth/me": { status: 401 }, "/auth/refresh": { status: 401 } });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

describe("rotas", () => {
  it("a raiz leva a Falar, que sem sessão manda para Entrar", async () => {
    renderAt(ROTAS.inicio);
    expect(await screen.findByRole("heading", { level: 1, name: "Entrar" })).toBeInTheDocument();
  });

  it("endereço desconhecido mostra a página não encontrada", () => {
    renderAt("/nao-existe");
    expect(screen.getByRole("heading", { name: "Página não encontrada" })).toBeInTheDocument();
  });

  it("toda página tem o link para pular ao conteúdo e a marca", () => {
    renderAt(ROTAS.termos);
    expect(screen.getByRole("link", { name: "Pular para o conteúdo" })).toHaveAttribute("href", "#conteudo");
    expect(screen.getByText("Sinalume")).toBeInTheDocument();
  });
});

describe("termos", () => {
  it("é um rascunho marcado como pendente de revisão jurídica e fala do áudio só em memória", () => {
    renderAt(ROTAS.termos);
    expect(screen.getByRole("note")).toHaveTextContent("pendente de revisão jurídica");
    expect(screen.getByText(/transcrito só em memória/)).toBeInTheDocument();
  });
});

describe("créditos", () => {
  it("mostra a licença GPL-3.0 dos sinais e abre os links externos com segurança", () => {
    renderAt(ROTAS.creditos);
    expect(screen.getByText(/Sinais do avatar/).closest("li")).toHaveTextContent("GPL-3.0");
    const links = screen.getAllByRole("link", { name: /Ver a fonte/ });
    expect(links.length).toBeGreaterThan(0);
    for (const link of links) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
      expect(link.getAttribute("href")).toMatch(/^https:\/\//);
      expect(within(link).getByText("(abre em nova aba)")).toBeInTheDocument();
    }
  });
});
