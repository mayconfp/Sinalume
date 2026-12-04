import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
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

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Entrar", () => {
  it("campos com autocomplete certo, senha sem limite de tamanho e formulário POST", async () => {
    fakeFetch({ "/auth/me": { status: 401 }, "/auth/refresh": { status: 401 } });
    renderAt("/entrar");
    const email = await screen.findByLabelText("E-mail");
    const senha = screen.getByLabelText("Senha");
    expect(email).toHaveAttribute("autocomplete", "username");
    expect(senha).toHaveAttribute("autocomplete", "current-password");
    expect(senha).toHaveAttribute("type", "password");
    expect(senha).not.toHaveAttribute("maxlength");
    expect(email.closest("form")).toHaveAttribute("method", "post");
  });

  it("valida antes de enviar, com erro ligado ao campo", async () => {
    const { chamadas } = fakeFetch({ "/auth/me": { status: 401 }, "/auth/refresh": { status: 401 } });
    renderAt("/entrar");
    await userEvent.click(await screen.findByRole("button", { name: "Entrar" }));
    expect(screen.getByLabelText("E-mail")).toHaveAccessibleDescription("Digite o seu e-mail.");
    expect(chamadas.some((c) => c.path === "/auth/login")).toBe(false);
  });

  it("senha errada mostra uma mensagem que não diz se o e-mail existe", async () => {
    fakeFetch({
      "/auth/me": { status: 401 },
      "/auth/refresh": { status: 401 },
      "/auth/login": { status: 401, body: { detail: "texto do servidor" } },
    });
    renderAt("/entrar");
    await userEvent.type(await screen.findByLabelText("E-mail"), "pessoa@exemplo.com");
    await userEvent.type(screen.getByLabelText("Senha"), "senha-errada-qualquer");
    await userEvent.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("E-mail ou senha incorretos.");
    expect(screen.queryByText("texto do servidor")).toBeNull();
  });

  it("depois do login vai só para rota interna, mesmo com next malicioso", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": [{ status: 401 }, { status: 200, body: USUARIO }],
      "/auth/refresh": { status: 401 },
      "/auth/login": { status: 200, body: { detail: "Login realizado", next: "//evil.com", mfa_required: false } },
    });
    renderAt("/entrar?next=https%3A%2F%2Fevil.com");
    await userEvent.type(await screen.findByLabelText("E-mail"), "pessoa@exemplo.com");
    await userEvent.type(screen.getByLabelText("Senha"), "cavalo-correto-bateria-grampo");
    await userEvent.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Falar" })).toBeInTheDocument();
    const login = chamadas.find((c) => c.path === "/auth/login");
    expect(JSON.parse(login?.init.body as string)).toMatchObject({ next: "/falar" });
  });
});

describe("Entrar com verificação em duas etapas", () => {
  async function passarDaSenha() {
    await userEvent.type(await screen.findByLabelText("E-mail"), "pessoa@exemplo.com");
    await userEvent.type(screen.getByLabelText("Senha"), "cavalo-correto-bateria-grampo");
    await userEvent.click(screen.getByRole("button", { name: "Entrar" }));
  }

  it("pede o código do app com autocomplete one-time-code e envia só o código", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": [{ status: 401 }, { status: 200, body: { ...USUARIO, mfa_enabled: true } }],
      "/auth/refresh": { status: 401 },
      "/auth/login": { status: 200, body: { detail: "Informe o código", next: "/falar", mfa_required: true } },
      "/auth/login/mfa": { status: 200, body: { detail: "Login realizado", next: "/falar", mfa_required: false } },
    });
    renderAt("/entrar");
    await passarDaSenha();
    const campo = await screen.findByLabelText("Código do aplicativo");
    expect(campo).toHaveAttribute("autocomplete", "one-time-code");
    expect(campo).toHaveAttribute("inputmode", "numeric");
    await userEvent.type(campo, "123 456");
    await userEvent.click(screen.getByRole("button", { name: "Confirmar" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Falar" })).toBeInTheDocument();
    const segundo = chamadas.find((c) => c.path === "/auth/login/mfa");
    expect(JSON.parse(segundo?.init.body as string)).toEqual({ code: "123456" });
  });

  it("aceita um código de recuperação no lugar do código do app", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": [{ status: 401 }, { status: 200, body: USUARIO }],
      "/auth/refresh": { status: 401 },
      "/auth/login": { status: 200, body: { detail: "Informe o código", next: "/falar", mfa_required: true } },
      "/auth/login/mfa": { status: 200, body: { detail: "Login realizado", next: "/falar", mfa_required: false } },
    });
    renderAt("/entrar");
    await passarDaSenha();
    await userEvent.click(await screen.findByRole("button", { name: "Usar um código de recuperação" }));
    await userEvent.type(screen.getByLabelText("Código de recuperação"), "abcde-fghij");
    await userEvent.click(screen.getByRole("button", { name: "Confirmar" }));
    await screen.findByRole("heading", { level: 1, name: "Falar" });
    const segundo = chamadas.find((c) => c.path === "/auth/login/mfa");
    expect(JSON.parse(segundo?.init.body as string)).toEqual({ recovery_code: "ABCDE-FGHIJ" });
  });

  it("código malformado não chama a API; código recusado mostra mensagem própria", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 401 },
      "/auth/refresh": { status: 401 },
      "/auth/login": { status: 200, body: { detail: "Informe o código", next: "/falar", mfa_required: true } },
      "/auth/login/mfa": { status: 401, body: { detail: "texto do servidor" } },
    });
    renderAt("/entrar");
    await passarDaSenha();
    const campo = await screen.findByLabelText("Código do aplicativo");
    await userEvent.type(campo, "12a");
    await userEvent.click(screen.getByRole("button", { name: "Confirmar" }));
    expect(campo).toHaveAccessibleDescription("Digite os 6 números do aplicativo.");
    expect(chamadas.some((c) => c.path === "/auth/login/mfa")).toBe(false);
    await userEvent.clear(campo);
    await userEvent.type(campo, "000000");
    const refreshAntes = chamadas.filter((c) => c.path === "/auth/refresh").length;
    await userEvent.click(screen.getByRole("button", { name: "Confirmar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Código não aceito.");
    expect(screen.queryByText("texto do servidor")).toBeNull();
    // 401 do segundo passo não dispara refresh (não há sessão ainda).
    expect(chamadas.filter((c) => c.path === "/auth/refresh")).toHaveLength(refreshAntes);
  });
});

describe("Cadastro", () => {
  it("exige e-mail, senha de 12+, termos e maioridade, sem chamar a API", async () => {
    const { chamadas } = fakeFetch({ "/auth/me": { status: 401 }, "/auth/refresh": { status: 401 } });
    renderAt("/cadastro");
    expect(await screen.findByLabelText("Senha", { exact: false, selector: "input" })).toHaveAttribute("autocomplete", "new-password");
    await userEvent.type(screen.getByLabelText("E-mail"), "pessoa@exemplo.com");
    await userEvent.type(screen.getByLabelText("Senha", { exact: false, selector: "input" }), "curta");
    await userEvent.click(screen.getByRole("button", { name: "Criar conta" }));
    expect(screen.getByText("Use 12 caracteres ou mais.")).toBeInTheDocument();
    expect(screen.getByText("Aceite os termos de uso para criar a conta.")).toBeInTheDocument();
    expect(screen.getByText(/maiores de 18 anos/)).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/auth/register")).toBe(false);
  });

  it("envia o cadastro e pede para abrir o link do e-mail; a senha sai da memória", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 401 },
      "/auth/refresh": { status: 401 },
      "/auth/register": { status: 202, body: { detail: "ok" } },
    });
    renderAt("/cadastro");
    await userEvent.type(await screen.findByLabelText("E-mail"), "pessoa@exemplo.com");
    await userEvent.type(screen.getByLabelText("Senha", { exact: false, selector: "input" }), "cavalo-correto-bateria-grampo");
    await userEvent.click(screen.getByRole("checkbox", { name: /termos de uso/ }));
    await userEvent.click(screen.getByRole("checkbox", { name: /18 anos/ }));
    await userEvent.click(screen.getByRole("button", { name: "Criar conta" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Enviamos um link para o seu e-mail.");
    const corpo: unknown = JSON.parse(chamadas.find((c) => c.path === "/auth/register")?.init.body as string);
    expect(corpo).toEqual({
      email: "pessoa@exemplo.com",
      password: "cavalo-correto-bateria-grampo",
      accept_terms: true,
      adult_declaration: true,
    });
  });
});

// Token falso no formato aceito pela tela (16 a 128 caracteres de [A-Za-z0-9_-]).
const TOKEN_FALSO = "t".repeat(20);

describe("Verificar e-mail", () => {
  it("tira o token da URL e confirma uma vez só, mesmo no StrictMode", async () => {
    window.history.replaceState(null, "", `/verificar-email#token=${TOKEN_FALSO}`);
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 401 },
      "/auth/refresh": { status: 401 },
      "/auth/verify-email": { status: 200, body: { detail: "E-mail confirmado" } },
    });
    render(
      <StrictMode>
        <MemoryRouter initialEntries={["/verificar-email"]}>
          <App />
        </MemoryRouter>
      </StrictMode>,
    );
    expect(await screen.findByText("E-mail confirmado.")).toBeInTheDocument();
    expect(window.location.hash).toBe("");
    const confirmacoes = chamadas.filter((c) => c.path === "/auth/verify-email");
    expect(confirmacoes).toHaveLength(1);
    expect(JSON.parse(confirmacoes[0]?.init.body as string)).toEqual({ token: TOKEN_FALSO });
  });

  it("token com formato estranho não é enviado", async () => {
    window.history.replaceState(null, "", "/verificar-email#token=<script>");
    const { chamadas } = fakeFetch({ "/auth/me": { status: 401 }, "/auth/refresh": { status: 401 } });
    renderAt("/verificar-email");
    expect(await screen.findByRole("alert")).toHaveTextContent("link está incompleto");
    await waitFor(() => {
      expect(chamadas.some((c) => c.path === "/auth/verify-email")).toBe(false);
    });
  });
});
