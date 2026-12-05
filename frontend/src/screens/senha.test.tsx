import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { definirCookieCsrf, fakeFetch } from "../test/fetch";

const TOKEN = "a".repeat(43);
const SEM_SESSAO = { "/auth/me": { status: 401 }, "/auth/refresh": { status: 401 } };
const SENHA = "uma frase longa e boa";

function renderAt(path: string, strict = false) {
  const arvore = (
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>
  );
  return render(strict ? <StrictMode>{arvore}</StrictMode> : arvore);
}

function corpo(init: RequestInit | undefined): unknown {
  return JSON.parse(init?.body as string);
}

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("Esqueci a senha", () => {
  it("valida o e-mail antes de enviar", async () => {
    const { chamadas } = fakeFetch(SEM_SESSAO);
    renderAt("/esqueci-a-senha");
    await userEvent.click(await screen.findByRole("button", { name: "Enviar link" }));
    expect(screen.getByLabelText("E-mail")).toHaveAccessibleDescription("Digite o seu e-mail.");
    expect(chamadas.some((c) => c.path === "/auth/password/forgot")).toBe(false);
  });

  it("manda o e-mail e mostra a mesma resposta, exista ou não a conta", async () => {
    const { chamadas } = fakeFetch({
      ...SEM_SESSAO,
      "/auth/password/forgot": { status: 202, body: { detail: "Se o e-mail existir, enviamos um link" } },
    });
    renderAt("/esqueci-a-senha");
    const campo = await screen.findByLabelText("E-mail");
    expect(campo).toHaveAttribute("autocomplete", "email");
    await userEvent.type(campo, "  pessoa@exemplo.com ");
    await userEvent.click(screen.getByRole("button", { name: "Enviar link" }));
    expect(await screen.findByText(/Se houver uma conta com este e-mail/)).toBeInTheDocument();
    const pedido = chamadas.find((c) => c.path === "/auth/password/forgot");
    expect(corpo(pedido?.init)).toEqual({ email: "pessoa@exemplo.com" });
  });

  it("limite de tentativas mostra o tempo de espera", async () => {
    fakeFetch({
      ...SEM_SESSAO,
      "/auth/password/forgot": { status: 429, body: { detail: "x" }, headers: { "Retry-After": "120" } },
    });
    renderAt("/esqueci-a-senha");
    await userEvent.type(await screen.findByLabelText("E-mail"), "pessoa@exemplo.com");
    await userEvent.click(screen.getByRole("button", { name: "Enviar link" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tente de novo em 2 min");
  });
});

describe("Criar senha nova", () => {
  it("tira o token do endereço, troca a senha uma vez e volta para Entrar", async () => {
    window.history.replaceState(null, "", `/redefinir-senha#token=${TOKEN}`);
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const { chamadas } = fakeFetch({
      ...SEM_SESSAO,
      "/auth/password/reset": { status: 200, body: { detail: "Senha alterada" } },
    });
    renderAt("/redefinir-senha", true);
    const nova = await screen.findByLabelText("Senha nova");
    expect(window.location.hash).toBe("");
    expect(nova).toHaveAttribute("autocomplete", "new-password");
    expect(nova).not.toHaveAttribute("maxlength");
    await userEvent.type(nova, SENHA);
    await userEvent.type(screen.getByLabelText("Repita a senha nova"), SENHA);
    await userEvent.click(screen.getByRole("button", { name: "Salvar senha nova" }));
    expect(await screen.findByText("Senha trocada. Entre com a senha nova.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Entrar" })).toBeInTheDocument();
    const trocas = chamadas.filter((c) => c.path === "/auth/password/reset");
    expect(trocas).toHaveLength(1);
    expect(corpo(trocas[0]?.init)).toEqual({ token: TOKEN, new_password: SENHA });
    expect(setItem).not.toHaveBeenCalled();
  });

  it("senhas diferentes ou curtas não chamam a API", async () => {
    window.history.replaceState(null, "", `/redefinir-senha#token=${TOKEN}`);
    const { chamadas } = fakeFetch(SEM_SESSAO);
    renderAt("/redefinir-senha");
    await userEvent.type(await screen.findByLabelText("Senha nova"), "curta");
    await userEvent.type(screen.getByLabelText("Repita a senha nova"), "outra");
    await userEvent.click(screen.getByRole("button", { name: "Salvar senha nova" }));
    expect(screen.getByLabelText("Senha nova")).toHaveAccessibleDescription(/Use 12 caracteres ou mais/);
    expect(screen.getByLabelText("Repita a senha nova")).toHaveAccessibleDescription("As duas senhas precisam ser iguais.");
    expect(chamadas.some((c) => c.path === "/auth/password/reset")).toBe(false);
  });

  it("link vencido ou senha recusada mostra o erro e o caminho para pedir outro link", async () => {
    window.history.replaceState(null, "", `/redefinir-senha#token=${TOKEN}`);
    fakeFetch({ ...SEM_SESSAO, "/auth/password/reset": { status: 400, body: { detail: "Link inválido" } } });
    renderAt("/redefinir-senha");
    await userEvent.type(await screen.findByLabelText("Senha nova"), SENHA);
    await userEvent.type(screen.getByLabelText("Repita a senha nova"), SENHA);
    await userEvent.click(screen.getByRole("button", { name: "Salvar senha nova" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Não deu para trocar a senha");
    expect(screen.queryByText("Link inválido")).not.toBeInTheDocument(); // o texto do backend nunca aparece cru
    expect(screen.getByRole("link", { name: "Pedir outro link" })).toHaveAttribute("href", "/esqueci-a-senha");
  });

  it.each([["sem token", ""], ["token malicioso", "#token=<script>alert(1)</script>"], ["token curto", "#token=abc"]])(
    "%s: não mostra o formulário nem chama a API",
    async (_nome, hash) => {
      window.history.replaceState(null, "", `/redefinir-senha${hash}`);
      const { chamadas } = fakeFetch(SEM_SESSAO);
      renderAt("/redefinir-senha");
      expect(await screen.findByRole("alert")).toHaveTextContent("link está incompleto");
      expect(screen.queryByLabelText("Senha nova")).not.toBeInTheDocument();
      await waitFor(() => {
        expect(chamadas.some((c) => c.path === "/auth/password/reset")).toBe(false);
      });
    },
  );
});
