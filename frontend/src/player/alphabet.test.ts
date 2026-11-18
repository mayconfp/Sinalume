import { describe, expect, it } from "vitest";

import { isGlossToken, MAX_TOKEN_CHARS } from "./alphabet";

describe("isGlossToken", () => {
  it.each(["EU", "SÃO_PAULO", "[PONTO]", "1S_IR_2S", "COMPRAR&DINHEIRO", "R$", "%", "ZANGADO(+)", "HIGIÊNICO"])("aceita %s", (token) => {
    expect(isGlossToken(token)).toBe(true);
  });

  it("aceita o nome em NFD (normaliza antes)", () => {
    expect(isGlossToken("HIGIÊNICO".normalize("NFD"))).toBe(true);
  });

  it.each(["", "eu", "<script>", "EU VOU", "😀", "PАULO", "A\u0000", "A".repeat(MAX_TOKEN_CHARS + 1)])("recusa %s", (token) => {
    expect(isGlossToken(token)).toBe(false);
  });
});
