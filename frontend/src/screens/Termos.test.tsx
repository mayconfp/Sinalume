import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { Creditos } from "./Creditos";
import { Termos } from "./Termos";

function termos(caminho = "/termos") {
  render(
    <MemoryRouter initialEntries={[caminho]}>
      <Termos />
    </MemoryRouter>,
  );
}

describe("Termos: tradução automática", () => {
  it("tem a seção com a âncora do aviso, os usos restritos e o link para os Termos do VLibras", () => {
    termos();
    const titulo = screen.getByRole("heading", { name: "Tradução automática" });
    expect(titulo).toHaveAttribute("id", "traducao-automatica");
    const lista = titulo.nextElementSibling as HTMLElement;
    expect(lista).toHaveTextContent("não substitui tradutor e intérprete de Libras");
    expect(lista).toHaveTextContent("atividades educacionais");
    expect(lista).toHaveTextContent("audiências judiciais, atos oficiais");
    const link = within(lista).getByRole("link", { name: /Termos de Uso do VLibras/ });
    expect(link).toHaveAttribute("href", "https://vlibras.gov.br/privacy.html");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("chegando pelo Saiba mais, rola até a seção", () => {
    const rolar = vi.fn();
    // O jsdom não implementa o scrollIntoView: entra só neste teste.
    Object.defineProperty(Element.prototype, "scrollIntoView", { value: rolar, configurable: true, writable: true });
    try {
      termos("/termos#traducao-automatica");
      expect(rolar).toHaveBeenCalledTimes(1);
      expect(rolar.mock.contexts[0]).toBe(screen.getByRole("heading", { name: "Tradução automática" }));
    } finally {
      Reflect.deleteProperty(Element.prototype, "scrollIntoView");
    }
  });
});

describe("Créditos", () => {
  it("leva aos Termos de Uso do VLibras", () => {
    render(
      <MemoryRouter>
        <Creditos />
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", { name: /Termos de Uso do VLibras/ });
    expect(link).toHaveAttribute("href", "https://vlibras.gov.br/privacy.html");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });
});
