import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { z } from "../lib/zod";
import { definirCookieCsrf, fakeFetch, headerDe } from "../test/fetch";
import { ApiError, assertInternalPath, readCsrfToken, request, resetClientForTests, setSessionExpiredListener } from "./client";

const Ok = z.object({ detail: z.string() });

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("caminhos", () => {
  it.each(["/auth/me", "/speech/gloss", "/gloss/translate", "/signs/classificar", "/translation/sentence", "/assistente/perguntar", "/tts/speak", "/rooms/invites/accept", "/rooms"])("aceita %s", (path) => {
    expect(() => {
      assertInternalPath(path);
    }).not.toThrow();
  });

  it.each([
    "https://evil.com/auth/me",
    "//evil.com/auth/me",
    "/auth/../../x",
    "/outra/rota",
    "/auth\\x",
    "javascript:alert(1)",
    "/auth/me#x",
    "/auth/m e",
    "/auth//evil.com",
    "/roomsx",
    "/rooms?x=1",
  ])("recusa %s antes do fetch", async (path) => {
    const { fn } = fakeFetch({});
    await expect(request(path, Ok)).rejects.toThrow("Caminho de API não permitido");
    expect(fn).not.toHaveBeenCalled();
  });
});

describe("requisição", () => {
  it("manda X-CSRF-Token só nos métodos que alteram estado, sempre same-origin e sem seguir redirect", async () => {
    const { chamadas } = fakeFetch({ "/auth/me": { status: 200, body: { detail: "x" } }, "/auth/logout": { status: 200, body: { detail: "x" } } });
    await request("/auth/me", Ok);
    await request("/auth/logout", Ok, { method: "POST" });
    expect(headerDe(chamadas[0], "X-CSRF-Token")).toBeNull();
    expect(headerDe(chamadas[1], "X-CSRF-Token")).toBe("csrf-1");
    for (const chamada of chamadas) {
      expect(chamada.init.credentials).toBe("same-origin");
      expect(chamada.init.redirect).toBe("error");
    }
  });

  it("resposta fora do schema vira erro, sem usar os dados", async () => {
    fakeFetch({ "/auth/me": { status: 200, body: { detail: 1, extra: "<script>" } } });
    await expect(request("/auth/me", Ok)).rejects.toMatchObject({ code: "resposta_invalida" });
  });

  it("erro leva só status, código e Retry-After, nunca o corpo", async () => {
    fakeFetch({ "/gloss/translate": { status: 429, body: { detail: "segredo do servidor" }, headers: { "Retry-After": "40" } } });
    const erro = await request("/gloss/translate", Ok, { method: "POST", json: {} }).catch((e: unknown) => e);
    expect(erro).toBeInstanceOf(ApiError);
    expect(erro).toMatchObject({ status: 429, code: "muitas_tentativas", retryAfterSeconds: 40 });
    expect((erro as Error).message).not.toContain("segredo");
  });

  it("lê o cookie de CSRF", () => {
    expect(readCsrfToken("a=1; __Host-sl_csrf=abc; b=2")).toBe("abc");
    expect(readCsrfToken("a=1")).toBeNull();
  });
});

describe("refresh", () => {
  it("dois 401 ao mesmo tempo geram um só refresh, e as duas chamadas são repetidas", async () => {
    let refreshes = 0;
    const { chamadas } = fakeFetch({
      "/auth/me": [{ status: 401 }, { status: 401 }, { status: 200, body: { detail: "ok" } }],
      "/auth/refresh": () => {
        refreshes += 1;
        return { status: 200, body: { detail: "Sessão renovada" } };
      },
    });
    const [a, b] = await Promise.all([request("/auth/me", Ok), request("/auth/me", Ok)]);
    expect(a.detail).toBe("ok");
    expect(b.detail).toBe("ok");
    expect(refreshes).toBe(1);
    expect(headerDe(chamadas.find((c) => c.path === "/auth/refresh"), "X-CSRF-Token")).toBe("csrf-1");
  });

  it("se outra aba já renovou (o cookie de CSRF mudou), não faz outro refresh", async () => {
    let refreshes = 0;
    fakeFetch({
      "/auth/me": [
        () => {
          definirCookieCsrf("csrf-2"); // outra aba renovou enquanto esta esperava
          return { status: 401 };
        },
        { status: 200, body: { detail: "ok" } },
      ],
      "/auth/refresh": () => {
        refreshes += 1;
        return { status: 200, body: { detail: "x" } };
      },
    });
    await expect(request("/auth/me", Ok)).resolves.toEqual({ detail: "ok" });
    expect(refreshes).toBe(0);
  });

  it("refresh que falha avisa o app (volta para Entrar) e não repete a chamada", async () => {
    const expirou = vi.fn();
    setSessionExpiredListener(expirou);
    const { chamadas } = fakeFetch({ "/auth/me": { status: 401 }, "/auth/refresh": { status: 401 } });
    await expect(request("/auth/me", Ok)).rejects.toMatchObject({ code: "nao_autenticado" });
    expect(expirou).toHaveBeenCalledOnce();
    expect(chamadas.filter((c) => c.path === "/auth/me")).toHaveLength(1);
  });

  it("sem cookie de sessão, o 401 não dispara refresh (visitante anônimo)", async () => {
    definirCookieCsrf(null);
    const { chamadas } = fakeFetch({ "/auth/me": { status: 401 } });
    await expect(request("/auth/me", Ok)).rejects.toMatchObject({ code: "nao_autenticado" });
    expect(chamadas.map((c) => c.path)).toEqual(["/auth/me"]);
  });

  it("login errado não tenta refresh", async () => {
    const { chamadas } = fakeFetch({ "/auth/login": { status: 401 } });
    await expect(request("/auth/login", Ok, { method: "POST", json: {} })).rejects.toMatchObject({ status: 401 });
    expect(chamadas.map((c) => c.path)).toEqual(["/auth/login"]);
  });
});
