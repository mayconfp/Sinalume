import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Campo } from "./Campo";

describe("Campo de senha", () => {
  it("Mostrar senha troca só o tipo do campo, com aria-pressed, e volta a ocultar", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    render(<Campo rotulo="Senha" type="password" autoComplete="current-password" defaultValue="segredo-123" />);
    const campo = screen.getByLabelText("Senha");
    const botao = screen.getByRole("button", { name: "Mostrar senha" });
    expect(campo).toHaveAttribute("type", "password");
    expect(botao).toHaveAttribute("aria-pressed", "false");
    expect(botao).toHaveAttribute("aria-controls", campo.id);

    await userEvent.click(botao);
    expect(campo).toHaveAttribute("type", "text");
    expect(campo).toHaveValue("segredo-123");
    expect(campo).toHaveAttribute("autocomplete", "current-password");
    expect(screen.getByRole("button", { name: "Ocultar senha" })).toHaveAttribute("aria-pressed", "true");

    await userEvent.click(screen.getByRole("button", { name: "Ocultar senha" }));
    expect(campo).toHaveAttribute("type", "password");
    expect(setItem).not.toHaveBeenCalled();
  });

  it("o botão não envia o formulário", async () => {
    const enviar = vi.fn();
    render(
      <form
        onSubmit={(evento) => {
          evento.preventDefault();
          enviar();
        }}
      >
        <Campo rotulo="Senha" type="password" />
      </form>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Mostrar senha" }));
    expect(enviar).not.toHaveBeenCalled();
  });

  it("campo que não é de senha não ganha o botão", () => {
    render(<Campo rotulo="E-mail" type="email" />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});
