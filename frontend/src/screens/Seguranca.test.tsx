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
const SEGREDO = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";
// Matriz 21×21 (versão 1): só o formato importa para o desenho.
const QR = Array.from({ length: 21 }, (_, y) => Array.from({ length: 21 }, (_, x) => ((x + y) % 3 === 0 ? "1" : "0")).join(""));
const CODIGOS = Array.from({ length: 10 }, (_, i) => `ABCD${"ABCDEFGHIJ"[i] ?? "A"}-FGHIJ`);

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

describe("Segurança: ativar o MFA", () => {
  it("pede a senha, mostra o QR como SVG e a chave em texto, e mostra os códigos uma vez", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const log = vi.spyOn(console, "log");
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/mfa": [
        { status: 200, body: { enabled: false, pending: false, recovery_codes_left: 0 } },
        { status: 200, body: { enabled: true, pending: false, recovery_codes_left: 10 } },
      ],
      "/auth/mfa/setup": {
        status: 200,
        body: { secret: SEGREDO, otpauth_uri: `otpauth://totp/Sinalume?secret=${SEGREDO}`, qr: QR },
      },
      "/auth/mfa/enable": { status: 200, body: { detail: "ok", recovery_codes: CODIGOS } },
    });
    renderAt("/conta/seguranca");
    await userEvent.click(await screen.findByRole("button", { name: "Ativar" }));
    const senha = screen.getByLabelText("Senha");
    expect(senha).toHaveAttribute("autocomplete", "current-password");
    expect(senha).not.toHaveAttribute("maxlength");
    await userEvent.type(senha, "cavalo-correto-bateria-grampo");
    await userEvent.click(screen.getByRole("button", { name: "Continuar" }));

    const qr = await screen.findByRole("img", { name: /QR code/ });
    expect(qr.tagName.toLowerCase()).toBe("svg");
    expect(qr.querySelectorAll("rect").length).toBeGreaterThan(1);
    expect(document.querySelector("img")).toBeNull(); // sem imagem data:
    expect(screen.getByTestId("chave")).toHaveTextContent("JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP");

    const campo = screen.getByLabelText("Código do aplicativo");
    expect(campo).toHaveAttribute("autocomplete", "one-time-code");
    await userEvent.type(campo, "123456");
    await userEvent.click(screen.getByRole("button", { name: "Ativar" }));

    const lista = await screen.findByRole("list", { name: "Códigos de recuperação" });
    expect(within(lista).getAllByRole("listitem")).toHaveLength(10);
    const concluir = screen.getByRole("button", { name: "Concluir" });
    expect(concluir).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /Guardei os códigos/ }));
    await userEvent.click(concluir);
    expect(await screen.findByText(/está ativa/)).toBeInTheDocument();
    expect(screen.queryByText(CODIGOS[0] ?? "")).toBeNull();

    expect(JSON.parse(chamadas.find((c) => c.path === "/auth/mfa/enable")?.init.body as string)).toEqual({ code: "123456" });
    // Nada sensível no armazenamento do navegador nem no console.
    const gravado = setItem.mock.calls.map((c) => c.join(" ")).join(" ");
    expect(gravado).not.toContain(SEGREDO);
    expect(CODIGOS.some((c) => gravado.includes(c))).toBe(false);
    expect(log).not.toHaveBeenCalled();
  });

  it("código do app malformado não chama a API", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/mfa": { status: 200, body: { enabled: false, pending: false, recovery_codes_left: 0 } },
      "/auth/mfa/setup": { status: 200, body: { secret: SEGREDO, otpauth_uri: "otpauth://totp/x", qr: QR } },
    });
    renderAt("/conta/seguranca");
    await userEvent.click(await screen.findByRole("button", { name: "Ativar" }));
    await userEvent.type(screen.getByLabelText("Senha"), "cavalo-correto-bateria-grampo");
    await userEvent.click(screen.getByRole("button", { name: "Continuar" }));
    await userEvent.type(await screen.findByLabelText("Código do aplicativo"), "12ab");
    await userEvent.click(screen.getByRole("button", { name: "Ativar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("6 números");
    expect(chamadas.some((c) => c.path === "/auth/mfa/enable")).toBe(false);
  });

  it("resposta fora do formato (QR com caractere estranho) não é desenhada", async () => {
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/auth/mfa": { status: 200, body: { enabled: false, pending: false, recovery_codes_left: 0 } },
      "/auth/mfa/setup": {
        status: 200,
        body: { secret: SEGREDO, otpauth_uri: "otpauth://totp/x", qr: [...QR.slice(1), "<svg onload=x>"] },
      },
    });
    renderAt("/conta/seguranca");
    await userEvent.click(await screen.findByRole("button", { name: "Ativar" }));
    await userEvent.type(screen.getByLabelText("Senha"), "cavalo-correto-bateria-grampo");
    await userEvent.click(screen.getByRole("button", { name: "Continuar" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /QR code/ })).toBeNull();
  });
});

describe("Segurança: MFA ativo", () => {
  it("desativar envia senha e código na mesma requisição", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: { ...USUARIO, mfa_enabled: true } },
      "/auth/mfa": [
        { status: 200, body: { enabled: true, pending: false, recovery_codes_left: 7 } },
        { status: 200, body: { enabled: false, pending: false, recovery_codes_left: 0 } },
      ],
      "/auth/mfa/disable": { status: 200, body: { detail: "ok" } },
    });
    renderAt("/conta/seguranca");
    expect(await screen.findByText(/restantes: 7/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Desativar" }));
    await userEvent.type(screen.getByLabelText("Senha"), "cavalo-correto-bateria-grampo");
    await userEvent.type(screen.getByLabelText("Código do aplicativo ou de recuperação"), "654321");
    await userEvent.click(screen.getByRole("button", { name: "Confirmar" }));
    expect(await screen.findByText("Verificação em duas etapas desativada.")).toBeInTheDocument();
    expect(JSON.parse(chamadas.find((c) => c.path === "/auth/mfa/disable")?.init.body as string)).toEqual({
      password: "cavalo-correto-bateria-grampo",
      code: "654321",
    });
  });

  it("novos códigos aceitam um código de recuperação e mostram a lista nova", async () => {
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: { ...USUARIO, mfa_enabled: true } },
      "/auth/mfa": { status: 200, body: { enabled: true, pending: false, recovery_codes_left: 1 } },
      "/auth/mfa/recovery-codes": { status: 200, body: { detail: "ok", recovery_codes: CODIGOS } },
    });
    renderAt("/conta/seguranca");
    await userEvent.click(await screen.findByRole("button", { name: "Gerar novos códigos de recuperação" }));
    await userEvent.type(screen.getByLabelText("Senha"), "cavalo-correto-bateria-grampo");
    await userEvent.type(screen.getByLabelText("Código do aplicativo ou de recuperação"), "abcde fghij");
    await userEvent.click(screen.getByRole("button", { name: "Confirmar" }));
    expect(await screen.findByRole("list", { name: "Códigos de recuperação" })).toBeInTheDocument();
    expect(JSON.parse(chamadas.find((c) => c.path === "/auth/mfa/recovery-codes")?.init.body as string)).toEqual({
      password: "cavalo-correto-bateria-grampo",
      recovery_code: "ABCDE-FGHIJ",
    });
  });

  it("sem sessão vai para Entrar", async () => {
    definirCookieCsrf(null);
    fakeFetch({});
    renderAt("/conta/seguranca");
    expect(await screen.findByRole("heading", { level: 1, name: "Entrar" })).toBeInTheDocument();
  });
});
