import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { encerrarSessao } from "../api/conta";
import { definirCookieCsrf, fakeFetch, headerDe } from "../test/fetch";

const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};
// Senhas de teste (nenhuma é real).
const SENHA_CERTA = "senha-certa-1234";
const SENHA_ERRADA = "senha-errada-123";
const SENHA_NOVA = "girassol-azul-trem-noturno";
const ESTE = "00000000-0000-4000-8000-0000000000aa";
const OUTRO = "00000000-0000-4000-8000-0000000000bb";
const SESSOES = [
  { id: ESTE, created_at: "2026-12-01T10:00:00Z", last_used_at: null, device_label: null, current: true },
  { id: OUTRO, created_at: "2026-11-30T10:00:00Z", last_used_at: "2026-12-01T09:00:00Z", device_label: "<b>Celular</b>", current: false },
];
const DADOS = {
  exported_at: "2026-12-05T10:00:00Z",
  account: {
    email: "pessoa@exemplo.com",
    role: "USER",
    created_at: "2026-11-18T10:00:00Z",
    email_verified_at: "2026-11-18T10:05:00Z",
    terms_version: "2026-11",
    terms_accepted_at: "2026-11-18T10:00:00Z",
    adult_declared_at: "2026-11-18T10:00:00Z",
    mfa_enabled_at: null,
  },
  sessions: SESSOES,
  calls: [],
  events: [{ action: "registered", created_at: "2026-11-18T10:00:00Z" }],
};

function abrir() {
  return render(
    <MemoryRouter initialEntries={["/conta"]}>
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
  vi.restoreAllMocks();
});

describe("tela Conta", () => {
  it("lista os aparelhos (nome como texto) e tira outro aparelho com CSRF", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/sessions": { status: 200, body: SESSOES },
      [`/auth/sessions/${OUTRO}`]: { status: 200, body: { detail: "Sessão encerrada" } },
    });
    abrir();
    const lista = within(await screen.findByRole("list", { name: "Aparelhos conectados" }));
    expect(lista.getByText("<b>Celular</b>")).toBeInTheDocument();
    expect(lista.getByText("(este aparelho)")).toBeInTheDocument();
    expect(document.querySelector("b")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Tirar este aparelho" }));
    expect(screen.queryByText("<b>Celular</b>")).toBeNull();
    const envio = chamadas.find((c) => c.path === `/auth/sessions/${OUTRO}`);
    expect(envio?.init.method).toBe("DELETE");
    expect(headerDe(envio, "X-CSRF-Token")).toBe("csrf-1");
  });

  it("id de sessão fora do formato nunca vira caminho da API", async () => {
    const { chamadas } = fakeFetch({});
    await expect(encerrarSessao("../account")).rejects.toThrow();
    expect(chamadas).toHaveLength(0);
  });

  it("troca a senha e limpa os campos; senha atual errada mostra o aviso", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/sessions": { status: 200, body: SESSOES },
      "/auth/password/change": [
        { status: 422, body: { detail: "Senha atual incorreta" } },
        { status: 200, body: { detail: "Senha alterada" } },
      ],
    });
    abrir();
    const atual = await screen.findByLabelText("Senha atual");
    const nova = screen.getByLabelText("Senha nova");
    await userEvent.type(atual, SENHA_ERRADA);
    await userEvent.type(nova, SENHA_NOVA);
    await userEvent.click(screen.getByRole("button", { name: "Trocar a senha" }));
    expect(await screen.findByText(/Senha não trocada/)).toBeInTheDocument();
    expect(atual).toHaveValue("");
    await userEvent.type(atual, SENHA_CERTA);
    await userEvent.type(nova, SENHA_NOVA);
    await userEvent.click(screen.getByRole("button", { name: "Trocar a senha" }));
    expect(await screen.findByText(/Senha trocada/)).toBeInTheDocument();
    const envio = chamadas.filter((c) => c.path === "/auth/password/change").at(-1);
    expect(JSON.parse(envio?.init.body as string)).toEqual({
      current_password: SENHA_CERTA,
      new_password: SENHA_NOVA,
    });
  });

  it("senha nova curta nem é enviada", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/sessions": { status: 200, body: SESSOES },
    });
    abrir();
    await userEvent.type(await screen.findByLabelText("Senha atual"), SENHA_CERTA);
    await userEvent.type(screen.getByLabelText("Senha nova"), "curta");
    await userEvent.click(screen.getByRole("button", { name: "Trocar a senha" }));
    expect(await screen.findByText("Use 12 caracteres ou mais.")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/auth/password/change")).toBe(false);
  });

  it("baixa os dados como arquivo só com a senha; resposta fora do formato não vira arquivo", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/sessions": { status: 200, body: SESSOES },
      "/auth/account/export": [
        { status: 200, body: { ...DADOS, account: { ...DADOS.account, password_hash: "x", role: "ROOT" } } },
        { status: 200, body: DADOS },
      ],
    });
    const criarUrl = vi.fn(() => "blob:teste");
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: criarUrl, revokeObjectURL: vi.fn() }));
    const clicar = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const guardar = vi.spyOn(Storage.prototype, "setItem");
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Baixar meus dados" }));
    const senha = screen.getByLabelText("Senha");
    expect(senha).toHaveAttribute("autocomplete", "current-password");
    expect(senha).not.toHaveAttribute("maxlength");
    expect(screen.queryByLabelText("Código do aplicativo ou de recuperação")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Baixar o arquivo" }));
    expect(screen.getByText("Digite a senha para baixar os dados.")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/auth/account/export")).toBe(false);
    await userEvent.type(senha, SENHA_CERTA);
    await userEvent.click(screen.getByRole("button", { name: "Baixar o arquivo" }));
    expect(await screen.findByText(/Algo deu errado no servidor/)).toBeInTheDocument();
    expect(criarUrl).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Senha")).toHaveValue("");
    await userEvent.type(screen.getByLabelText("Senha"), SENHA_CERTA);
    await userEvent.click(screen.getByRole("button", { name: "Baixar o arquivo" }));
    await vi.waitFor(() => {
      expect(clicar).toHaveBeenCalledTimes(1);
    });
    expect(criarUrl).toHaveBeenCalledTimes(1);
    expect(guardar).not.toHaveBeenCalled();
    expect(await screen.findByText("Arquivo baixado. Enviamos um aviso para o seu e-mail.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Senha")).toBeNull();
    const envio = chamadas.filter((c) => c.path === "/auth/account/export").at(-1);
    expect(envio?.init.method).toBe("POST");
    expect(JSON.parse(envio?.init.body as string)).toEqual({ password: SENHA_CERTA });
  });

  it("com o MFA ativo, baixar os dados pede também o código; senha errada mostra mensagem própria", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: { ...USUARIO, mfa_enabled: true } },
      "/auth/sessions": { status: 200, body: SESSOES },
      "/auth/account/export": [
        { status: 400, body: { detail: "texto do servidor" } },
        { status: 200, body: DADOS },
      ],
    });
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:teste"), revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    abrir();
    const secao = async () => within(await screen.findByRole("region", { name: "Seus dados" }));
    await userEvent.click(await screen.findByRole("button", { name: "Baixar meus dados" }));
    await userEvent.type(screen.getByLabelText("Senha"), SENHA_CERTA);
    await userEvent.click(screen.getByRole("button", { name: "Baixar o arquivo" }));
    expect(screen.getByText("Digite os 6 números do aplicativo ou um código de recuperação.")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/auth/account/export")).toBe(false);
    await userEvent.type(screen.getByLabelText("Senha"), "x");
    await userEvent.type((await secao()).getByLabelText("Código do aplicativo ou de recuperação"), "123 456");
    await userEvent.click(screen.getByRole("button", { name: "Baixar o arquivo" }));
    expect(await screen.findByText("Senha ou código não aceitos. Os dados não foram baixados.")).toBeInTheDocument();
    expect(screen.queryByText("texto do servidor")).toBeNull();
    expect((await secao()).getByLabelText("Código do aplicativo ou de recuperação")).toHaveValue("");
    await userEvent.type(screen.getByLabelText("Senha"), SENHA_CERTA);
    await userEvent.type((await secao()).getByLabelText("Código do aplicativo ou de recuperação"), "abcde-fghij");
    await userEvent.click(screen.getByRole("button", { name: "Baixar o arquivo" }));
    expect(await screen.findByText("Arquivo baixado. Enviamos um aviso para o seu e-mail.")).toBeInTheDocument();
    const envio = chamadas.filter((c) => c.path === "/auth/account/export").at(-1);
    expect(JSON.parse(envio?.init.body as string)).toEqual({ password: SENHA_CERTA, recovery_code: "ABCDE-FGHIJ" });
  });

  it("com o MFA ativo, trocar a senha e apagar a conta enviam o código", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: { ...USUARIO, mfa_enabled: true } },
      "/auth/sessions": { status: 200, body: SESSOES },
      "/auth/password/change": { status: 200, body: { detail: "Senha alterada" } },
      "/auth/account": { status: 200, body: { detail: "Conta excluída" } },
      "/auth/logout": { status: 401, body: { detail: "Não autenticado" } },
    });
    abrir();
    await userEvent.type(await screen.findByLabelText("Senha atual"), SENHA_CERTA);
    await userEvent.type(screen.getByLabelText("Senha nova", { exact: false, selector: "input" }), "cavalo-correto-bateria-grampo");
    const codigos = screen.getAllByLabelText("Código do aplicativo ou de recuperação");
    expect(codigos).toHaveLength(1);
    await userEvent.type(codigos[0] as HTMLElement, "654321");
    await userEvent.click(screen.getByRole("button", { name: "Trocar a senha" }));
    expect(await screen.findByText(/Senha trocada/)).toBeInTheDocument();
    const troca = chamadas.find((c) => c.path === "/auth/password/change");
    expect(JSON.parse(troca?.init.body as string)).toEqual({
      current_password: SENHA_CERTA,
      new_password: "cavalo-correto-bateria-grampo",
      code: "654321",
    });
    await userEvent.click(screen.getByRole("button", { name: "Quero apagar a conta" }));
    await userEvent.click(screen.getByRole("checkbox", { name: /não volta depois de apagada/ }));
    await userEvent.type(screen.getByLabelText("Senha"), SENHA_CERTA);
    await userEvent.click(screen.getByRole("button", { name: "Apagar a conta" }));
    expect(screen.getByText("Digite os 6 números do aplicativo ou um código de recuperação.")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/auth/account")).toBe(false);
    const campos = screen.getAllByLabelText("Código do aplicativo ou de recuperação");
    await userEvent.type(campos.at(-1) as HTMLElement, "111222");
    await userEvent.click(screen.getByRole("button", { name: "Apagar a conta" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Entrar" })).toBeInTheDocument();
    const apagar = chamadas.find((c) => c.path === "/auth/account");
    expect(JSON.parse(apagar?.init.body as string)).toEqual({ password: SENHA_CERTA, code: "111222" });
  });

  it("apagar a conta pede a confirmação e a senha, e depois volta para Entrar", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/sessions": { status: 200, body: SESSOES },
      "/auth/account": { status: 200, body: { detail: "Conta excluída" } },
      "/auth/logout": { status: 401, body: { detail: "Não autenticado" } },
    });
    abrir();
    await userEvent.click(await screen.findByRole("button", { name: "Quero apagar a conta" }));
    await userEvent.type(screen.getByLabelText("Senha"), SENHA_CERTA);
    await userEvent.click(screen.getByRole("button", { name: "Apagar a conta" }));
    expect(screen.getByText("Marque que você entendeu e digite a senha.")).toBeInTheDocument();
    expect(chamadas.some((c) => c.path === "/auth/account")).toBe(false);
    await userEvent.click(screen.getByRole("checkbox", { name: /não volta depois de apagada/ }));
    await userEvent.click(screen.getByRole("button", { name: "Apagar a conta" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Entrar" })).toBeInTheDocument();
    const envio = chamadas.find((c) => c.path === "/auth/account");
    expect(envio?.init.method).toBe("DELETE");
    expect(JSON.parse(envio?.init.body as string)).toEqual({ password: SENHA_CERTA });
  });
});
