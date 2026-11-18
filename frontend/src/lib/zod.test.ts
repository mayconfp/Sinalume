import { describe, expect, it } from "vitest";

import { z } from "./zod";

describe("Zod", () => {
  it("roda em modo jitless (sem new Function, por causa do CSP e do Trusted Types)", () => {
    expect(z.config().jitless).toBe(true);
  });

  it("continua validando objetos", () => {
    const schema = z.object({ frase: z.string().max(5) }).strict();
    expect(schema.safeParse({ frase: "oi" }).success).toBe(true);
    expect(schema.safeParse({ frase: "longa demais" }).success).toBe(false);
    expect(schema.safeParse({ frase: "oi", extra: 1 }).success).toBe(false);
  });
});
