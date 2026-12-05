import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { AvisoTraducao } from "./AvisoTraducao";

function mostrar(curto = false) {
  render(
    <MemoryRouter>
      <AvisoTraducao curto={curto} />
    </MemoryRouter>,
  );
  return screen.getByRole("note");
}

describe("aviso da tradução automática", () => {
  it("diz que não substitui intérprete, cita os usos restritos e leva aos Termos", () => {
    const aviso = mostrar();
    expect(aviso).toHaveTextContent("Tradução automática: pode errar e não substitui intérprete de Libras.");
    expect(aviso).toHaveTextContent("Em aulas, audiências, atos oficiais e vídeos publicados, use um intérprete.");
    expect(screen.getByRole("link", { name: "Saiba mais" })).toHaveAttribute("href", "/termos#traducao-automatica");
  });

  it("na versão curta, fica só o essencial e o link", () => {
    const aviso = mostrar(true);
    expect(aviso).toHaveTextContent("não substitui intérprete de Libras");
    expect(aviso).not.toHaveTextContent("audiências");
    expect(screen.getByRole("link", { name: "Saiba mais" })).toBeInTheDocument();
  });

  it("não tem como fechar", () => {
    mostrar();
    expect(screen.queryByRole("button")).toBeNull();
  });
});
