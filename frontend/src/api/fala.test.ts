import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { wavFalso } from "../test/audio";
import { definirCookieCsrf, fakeFetch, headerDe } from "../test/fetch";
import { ApiError, resetClientForTests } from "./client";
import { ehWav, falarFrase, MAX_BYTES_FALA } from "./fala";

beforeEach(() => {
  resetClientForTests();
  definirCookieCsrf("csrf-1");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("falarFrase", () => {
  it("manda só o texto, com CSRF, e devolve o WAV", async () => {
    const { chamadas } = fakeFetch({ "/tts/speak": { status: 200, bruto: wavFalso(), headers: { "Content-Type": "audio/wav" } } });
    const dados = await falarFrase("Bom dia.");
    expect(dados.byteLength).toBe(144);
    const envio = chamadas[0];
    expect(envio?.init.method).toBe("POST");
    expect(JSON.parse(envio?.init.body as string)).toEqual({ texto: "Bom dia." });
    expect(headerDe(envio, "X-CSRF-Token")).toBe("csrf-1");
    expect(headerDe(envio, "Accept")).toBe("audio/wav");
    expect(envio?.init.credentials).toBe("same-origin");
  });

  it.each([
    ["outro tipo", { "Content-Type": "text/html" }, wavFalso()],
    ["JSON no lugar do áudio", { "Content-Type": "application/json" }, wavFalso()],
    ["tamanho declarado acima do teto", { "Content-Type": "audio/wav", "Content-Length": String(MAX_BYTES_FALA + 1) }, wavFalso()],
    ["não é WAV", { "Content-Type": "audio/wav" }, new Uint8Array(100).buffer],
    ["vazio", { "Content-Type": "audio/wav" }, new ArrayBuffer(0)],
  ])("recusa resposta: %s", async (_caso, headers, bruto) => {
    fakeFetch({ "/tts/speak": { status: 200, bruto, headers } });
    await expect(falarFrase("Oi.")).rejects.toMatchObject({ code: "resposta_invalida" });
  });

  it("erro da API vira ApiError com o código, sem o corpo", async () => {
    fakeFetch({ "/tts/speak": { status: 429, body: { detail: "texto do servidor" } } });
    const erro: unknown = await falarFrase("Oi.").catch((e: unknown) => e);
    expect(erro).toBeInstanceOf(ApiError);
    expect((erro as ApiError).code).toBe("muitas_tentativas");
    expect(String(erro)).not.toContain("texto do servidor");
  });
});

describe("ehWav", () => {
  it("confere RIFF e WAVE e o tamanho mínimo", () => {
    expect(ehWav(wavFalso())).toBe(true);
    expect(ehWav(wavFalso().slice(0, 40))).toBe(false);
    const errado = new Uint8Array(wavFalso());
    errado[8] = 0x41;
    expect(ehWav(errado.buffer)).toBe(false);
  });
});
