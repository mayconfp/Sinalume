import { afterEach, describe, expect, it, vi } from "vitest";

import { aceitarConvite, Convite, encerrarChamada, isIdChamada, isTokenConvite, lerChamada, TokenSala, tokenDaSala } from "./chamada";
import { fakeFetch } from "../test/fetch";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("api da chamada", () => {
  it.each([null, "", "1", "../auth/me", "11111111-1111-4111-8111-111111111111/../x", "11111111111141118111111111111111"])(
    "id inválido (%s) não vira caminho",
    (valor) => {
      expect(isIdChamada(valor)).toBe(false);
    },
  );

  it("funções com id inválido nem chamam o fetch", () => {
    const { fn } = fakeFetch({});
    expect(() => lerChamada("../auth/me")).toThrow();
    expect(() => tokenDaSala("x")).toThrow();
    expect(() => encerrarChamada("x")).toThrow();
    expect(fn).not.toHaveBeenCalled();
  });

  it("convite só no formato do servidor", async () => {
    expect(isTokenConvite("a".repeat(43))).toBe(true);
    expect(isTokenConvite("a".repeat(42))).toBe(false);
    expect(isTokenConvite("a".repeat(42) + "=")).toBe(false);
    const { fn } = fakeFetch({});
    await expect(aceitarConvite("<script>")).rejects.toThrow();
    expect(fn).not.toHaveBeenCalled();
  });

  it("schemas recusam esquemas de URL inesperados", () => {
    expect(Convite.safeParse({ url: "javascript:alert(1)", expires_at: "x" }).success).toBe(false);
    expect(Convite.safeParse({ url: "https://app.test/chamada/entrar#convite=x", expires_at: "x" }).success).toBe(true);
    expect(TokenSala.safeParse({ url: "https://lk.test", token: "x".repeat(40) }).success).toBe(false);
    expect(TokenSala.safeParse({ url: "wss://lk.test", token: "x".repeat(40) }).success).toBe(true);
  });
});
