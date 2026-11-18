import { describe, expect, it } from "vitest";

import { safeNext } from "./next";

describe("safeNext", () => {
  it.each([
    ["/falar", "/falar"],
    ["/termos", "/termos"],
    ["/falar?x=1#y", "/falar"],
  ])("aceita %s", (value, expected) => {
    expect(safeNext(value)).toBe(expected);
  });

  it.each([
    null,
    "",
    "//evil.com",
    "/\\evil.com",
    "\\\\evil.com",
    "https://evil.com",
    "http:evil.com",
    "javascript:alert(1)",
    "/%2F%2Fevil.com",
    "/falar\nhttps://evil.com",
    "\t//evil.com",
    "/entrar",
    "/cadastro",
    "/auth/logout",
    "/qualquer",
    "/" + "a".repeat(600),
  ])("recusa %s e vai para Falar", (value) => {
    expect(safeNext(value)).toBe("/falar");
  });
});
