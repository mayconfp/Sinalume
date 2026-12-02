import { describe, expect, it } from "vitest";

import { corpoDoSinal } from "../api/sinais";
import { C } from "./constantes";
import { lerDoWorker, lerParaWorker, TAMANHO_PONTOS, TAMANHO_TENSOR } from "./mensagens";
import { urlPermitida } from "./trustedWorker";

describe("mensagens do worker para a página", () => {
  it("aceita só os formatos fechados", () => {
    expect(lerDoWorker({ tipo: "pronto" })).toEqual({ tipo: "pronto" });
    const pontos = new Float32Array(TAMANHO_PONTOS).fill(Number.NaN);
    pontos[0] = 0.5;
    const extra = { bracos: true, cabeca: Float32Array.of(5, -3, 2), recorte: Float32Array.of(0.3, 0.1, 0.4, 0.5) };
    expect(lerDoWorker({ tipo: "processado", maos: true, corpo: false, rosto: true, pontos, ...extra })).not.toBeNull();
    expect(lerDoWorker({ tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR), quadros: 40, duracaoMs: 1300 })).not.toBeNull();
    expect(lerDoWorker({ tipo: "descartado", motivo: "curta" })).not.toBeNull();
  });

  it.each([
    null,
    "pronto",
    [],
    { tipo: "outro" },
    { tipo: "pronto", extra: 1 },
    { tipo: "erro", motivo: "<img src=x>" },
    { tipo: "processado", maos: "sim", corpo: false, rosto: true, pontos: new Float32Array(98) },
    { tipo: "processado", maos: true, corpo: false, rosto: true }, // sem pontos
    {
      tipo: "processado", maos: true, corpo: true, bracos: true, rosto: true, pontos: new Float32Array(98),
      cabeca: Float32Array.of(5, -3, 2), recorte: new Float32Array(4), malha: new Float32Array(1434),
    }, // campo a mais (malha do rosto): recusado
    {
      tipo: "processado", maos: true, corpo: true, bracos: true, rosto: true, pontos: new Float32Array(98),
      cabeca: Float32Array.of(500, 0, 0), recorte: new Float32Array(4),
    }, // ângulo impossível
    { tipo: "processado", maos: true, corpo: false, rosto: true, pontos: new Float32Array(98 + 956) }, // malha do rosto: não
    { tipo: "processado", maos: true, corpo: false, rosto: true, pontos: new Float32Array(98).fill(1e9) },
    { tipo: "sinal", tensor: new Float32Array(10), quadros: 40, duracaoMs: 1300 },
    { tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR) }, // sem quadros e duração
    { tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR), quadros: 1.5, duracaoMs: 1300 },
    { tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR), quadros: 40, duracaoMs: -1 },
    { tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR).fill(Number.NaN) },
    { tipo: "sinal", tensor: Array.from({ length: TAMANHO_TENSOR }, () => 0) },
    { tipo: "descartado", motivo: "x" },
  ])("recusa %j", (m) => {
    expect(lerDoWorker(m)).toBeNull();
  });
});

describe("mensagens da página para o worker", () => {
  it("aceita iniciar e parar sem campos extras", () => {
    expect(lerParaWorker({ tipo: "iniciar" })).toEqual({ tipo: "iniciar" });
    expect(lerParaWorker({ tipo: "parar" })).toEqual({ tipo: "parar" });
    expect(lerParaWorker({ tipo: "parar", x: 1 })).toBeNull();
  });

  it("quadro só com ImageBitmap (nunca outra coisa)", () => {
    expect(lerParaWorker({ tipo: "quadro", imagem: "data:image/png;base64,x", tMs: 1 })).toBeNull();
    expect(lerParaWorker({ tipo: "quadro", imagem: {}, tMs: 1 })).toBeNull();
  });
});

describe("corpo enviado à API", () => {
  it("cabeçalho SGN1 com as versões e o tensor em float32 little-endian", async () => {
    const tensor = new Float32Array(TAMANHO_TENSOR).map((_, i) => i / 1000);
    const blob = corpoDoSinal(tensor);
    expect(blob.type).toBe("application/octet-stream");
    const view = new DataView(await blob.arrayBuffer());
    expect(view.byteLength).toBe(12 + TAMANHO_TENSOR * 4);
    expect([0, 1, 2, 3].map((i) => String.fromCharCode(view.getUint8(i))).join("")).toBe("SGN1");
    expect(view.getUint16(4, true)).toBe(C.versao_normalizacao);
    expect(view.getUint16(6, true)).toBe(C.versao_rosto);
    expect(view.getUint16(8, true)).toBe(C.n_quadros);
    expect(view.getUint16(10, true)).toBe(178);
    expect(view.getFloat32(12 + 5 * 4, true)).toBeCloseTo(0.005);
  });

  it("recusa tensor de outro tamanho ou com NaN", () => {
    expect(() => corpoDoSinal(new Float32Array(10))).toThrow();
    expect(() => corpoDoSinal(new Float32Array(TAMANHO_TENSOR).fill(Number.NaN))).toThrow();
  });
});

describe("política de Trusted Types do worker", () => {
  it("recusa qualquer URL que não seja a do worker do build", () => {
    for (const url of ["/assets/outro.js", "https://evil.example/w.js", "data:text/javascript,1", "blob:x"]) {
      expect(() => urlPermitida(url)).toThrow(TypeError);
    }
  });
});
