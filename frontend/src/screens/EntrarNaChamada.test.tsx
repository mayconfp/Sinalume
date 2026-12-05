import { render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { resetClientForTests } from "../api/client";
import { lerConviteDoEndereco, pegarConvite } from "../chamada/convitePendente";
import { definirCookieCsrf, fakeFetch } from "../test/fetch";

vi.mock("livekit-client", async () => (await import("../test/livekit")).livekitFalso);

const USUARIO = {
  id: "00000000-0000-4000-8000-000000000001",
  role: "USER",
  email: "pessoa@exemplo.com",
  email_verified: true,
  mfa_enabled: false,
  created_at: "2026-11-18T10:00:00Z",
};
const ID = "11111111-1111-4111-8111-111111111111";
const TOKEN = "Ab3_-".repeat(8) + "xyz";

function Endereco() {
  const local = useLocation();
  return <output data-testid="endereco">{local.pathname + local.search}</output>;
}

/** O MemoryRouter não lê o window.location: o fragmento entra pelo endereço real da página (jsdom). */
function abrirLink(hash: string) {
  window.history.replaceState(null, "", `/chamada/entrar${hash}`);
  return render(
    <StrictMode>
      <MemoryRouter initialEntries={["/chamada/entrar"]}>
        <App />
        <Endereco />
      </MemoryRouter>
    </StrictMode>,
  );
}

beforeEach(() => {
  resetClientForTests();
  pegarConvite(); // começa sem convite em memória
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("convite da chamada", () => {
  it("lê o #convite, limpa o endereço e guarda só em memória", () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    window.history.replaceState(null, "", `/chamada/entrar?x=1#convite=${TOKEN}`);
    lerConviteDoEndereco();
    expect(window.location.hash).toBe("");
    expect(window.location.pathname + window.location.search).toBe("/chamada/entrar?x=1");
    expect(setItem).not.toHaveBeenCalled();
    expect(pegarConvite()).toBe(TOKEN);
    expect(pegarConvite()).toBeNull(); // uso único
  });

  it.each(["#convite=curto", `#convite=${TOKEN}/`, `#convite=${TOKEN.slice(0, 42)}<`, "#outra=coisa"])(
    "fragmento malformado (%s) é descartado",
    (hash) => {
      window.history.replaceState(null, "", `/chamada/entrar${hash}`);
      lerConviteDoEndereco();
      expect(pegarConvite()).toBeNull();
    },
  );

  it("logado: aceita o convite uma vez só (StrictMode) e leva para a chamada", async () => {
    definirCookieCsrf("csrf-1");
    const { chamadas } = fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/rooms/invites/accept": { status: 200, body: { call_id: ID } },
      [`/rooms/${ID}`]: {
        status: 200,
        body: { id: ID, role: "guest", expires_at: "x", ended: false, has_guest: true, other_present: false },
      },
    });
    abrirLink(`#convite=${TOKEN}`);
    await waitFor(() => {
      expect(screen.getByTestId("endereco")).toHaveTextContent(`/chamada?c=${ID}`);
    });
    const aceites = chamadas.filter((c) => c.path === "/rooms/invites/accept");
    expect(aceites).toHaveLength(1);
    expect(JSON.parse(aceites[0]?.init.body as string)).toEqual({ token: TOKEN });
    expect(window.location.hash).toBe("");
  });

  it("sem sessão: vai para Entrar com o destino de volta, e o convite continua em memória", async () => {
    definirCookieCsrf(null);
    fakeFetch({});
    abrirLink(`#convite=${TOKEN}`);
    await waitFor(() => {
      expect(screen.getByTestId("endereco")).toHaveTextContent("/entrar?next=%2Fchamada%2Fentrar");
    });
    expect(window.location.hash).toBe("");
    expect(pegarConvite()).toBe(TOKEN);
  });

  it("convite recusado mostra a mensagem do convite, sem detalhe do servidor", async () => {
    definirCookieCsrf("csrf-1");
    fakeFetch({
      "/auth/me": { status: 200, body: USUARIO },
      "/rooms/invites/accept": { status: 400, body: { detail: "<b>interno</b>" } },
    });
    abrirLink(`#convite=${TOKEN}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("Convite inválido ou vencido. Peça um link novo a quem convidou.");
    expect(screen.queryByText(/interno/)).not.toBeInTheDocument();
  });

  it("link sem convite avisa para abrir de novo", async () => {
    definirCookieCsrf("csrf-1");
    fakeFetch({ "/auth/me": { status: 200, body: USUARIO } });
    abrirLink("");
    expect(await screen.findByRole("alert")).toHaveTextContent("Abra de novo o link que você recebeu.");
  });
});
