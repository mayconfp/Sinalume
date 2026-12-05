import { describe, expect, it } from "vitest";

import { corpoDoSinal } from "../api/sinais";
import { MAX_BYTES_PESOS } from "./classificador";
import { C } from "./constantes";
import { lerDoWorker, lerParaWorker, TAMANHO_PONTOS, TAMANHO_TENSOR } from "./mensagens";
import { urlPermitida } from "./trustedWorker";

describe("mensagens do worker para a página", () => {
  it("aceita só os formatos fechados", () => {
    expect(lerDoWorker({ tipo: "pronto", delegado: "GPU" })).toEqual({ tipo: "pronto", delegado: "GPU" });
    expect(lerDoWorker({ tipo: "pronto", delegado: "CPU" })).toEqual({ tipo: "pronto", delegado: "CPU" });
    const pontos = new Float32Array(TAMANHO_PONTOS).fill(Number.NaN);
    pontos[0] = 0.5;
    const extra = {
      bracos: true,
      cabeca: Float32Array.of(5, -3, 2),
      recorte: Float32Array.of(0.3, 0.1, 0.4, 0.5),
      tempos: Float32Array.of(12, 8, Number.NaN),
    };
    expect(lerDoWorker({ tipo: "processado", maos: true, corpo: false, rosto: true, pontos, ...extra })).not.toBeNull();
    expect(lerDoWorker({ tipo: "sinal", tensor: new Float32Array(TAMANHO_TENSOR), quadros: 40, duracaoMs: 1300 })).not.toBeNull();
    expect(lerDoWorker({ tipo: "descartado", motivo: "curta" })).not.toBeNull();
    expect(lerDoWorker({ tipo: "classificador", pronto: true })).toEqual({ tipo: "classificador", pronto: true });
    const classificado = {
      tipo: "classificado",
      sinal: "AZUL",
      candidatos: [{ sinal: "AZUL", probabilidade: 0.8 }, { sinal: "CASA", probabilidade: 0.1 }],
      quadros: 40,
      duracaoMs: 1300,
      ms: 12,
    };
    expect(lerDoWorker(classificado)).toEqual(classificado);
    expect(lerDoWorker({ ...classificado, sinal: null })).not.toBeNull();
    expect(lerDoWorker({ tipo: "palpite", sinal: "AZUL" })).toEqual({ tipo: "palpite", sinal: "AZUL" });
    expect(lerDoWorker({ tipo: "palpite", sinal: null })).toEqual({ tipo: "palpite", sinal: null });
    expect(lerDoWorker({ tipo: "livre" })).toEqual({ tipo: "livre" });
    expect(lerDoWorker({ tipo: "renovar" })).toEqual({ tipo: "renovar" });
    const modo = { tipo: "modo", extracao: "servidor", classificacao: "aparelho", idaEVoltaMs: 120, preparoMs: 18 };
    expect(lerDoWorker(modo)).toEqual(modo);
    expect(lerDoWorker({ ...modo, extracao: "aparelho", idaEVoltaMs: null, preparoMs: null })).not.toBeNull();
  });

  it.each([
    null,
    "pronto",
    [],
    { tipo: "outro" },
    { tipo: "pronto", extra: 1 },
    { tipo: "pronto" }, // sem o delegado
    { tipo: "pronto", delegado: "<b>GPU</b>" },
    {
      tipo: "processado", maos: true, corpo: true, bracos: true, rosto: true, pontos: new Float32Array(98),
      cabeca: Float32Array.of(5, -3, 2), recorte: new Float32Array(4), tempos: Float32Array.of(-1, 8, 9),
    }, // tempo negativo
    {
      tipo: "processado", maos: true, corpo: true, bracos: true, rosto: true, pontos: new Float32Array(98),
      cabeca: Float32Array.of(5, -3, 2), recorte: new Float32Array(4), tempos: Float32Array.of(1, 2),
    }, // tempos incompletos
    { tipo: "erro", motivo: "<img src=x>" },
    { tipo: "erro", motivo: "quadro" }, // virou "livre"
    { tipo: "livre", quadro: 1 },
    { tipo: "renovar", url: "/auth/refresh" },
    { tipo: "modo", extracao: "nuvem", classificacao: "aparelho", idaEVoltaMs: null, preparoMs: null },
    { tipo: "modo", extracao: "servidor", classificacao: "servidor", idaEVoltaMs: -1, preparoMs: null },
    { tipo: "modo", extracao: "servidor", classificacao: "servidor", idaEVoltaMs: "120", preparoMs: null },
    { tipo: "modo", extracao: "servidor", classificacao: "servidor", idaEVoltaMs: 1, preparoMs: Number.NaN },
    { tipo: "modo", extracao: "servidor", classificacao: "servidor", idaEVoltaMs: 1, preparoMs: 1e9 },
    { tipo: "modo", extracao: "servidor", classificacao: "servidor", idaEVoltaMs: 1 }, // sem o preparo
    { tipo: "modo", extracao: "servidor", classificacao: "servidor" }, // sem a ida e volta
    { tipo: "modo", extracao: "servidor", classificacao: "servidor", idaEVoltaMs: 1, preparoMs: 1, imagem: "x" },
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
    { tipo: "classificador", pronto: "sim" },
    { tipo: "classificador", pronto: true, pesos: [1] },
    { tipo: "classificado", sinal: "AZUL", candidatos: [], quadros: 40, duracaoMs: 1300 }, // sem o tempo
    { tipo: "classificado", sinal: "A".repeat(65), candidatos: [], quadros: 40, duracaoMs: 1300, ms: 1 },
    { tipo: "classificado", sinal: "", candidatos: [], quadros: 40, duracaoMs: 1300, ms: 1 },
    { tipo: "classificado", sinal: 1, candidatos: [], quadros: 40, duracaoMs: 1300, ms: 1 },
    { tipo: "classificado", sinal: null, candidatos: [{ sinal: "A", probabilidade: 2 }], quadros: 40, duracaoMs: 1300, ms: 1 },
    { tipo: "classificado", sinal: null, candidatos: [{ sinal: "A", probabilidade: 0.1, x: 1 }], quadros: 40, duracaoMs: 1300, ms: 1 },
    {
      tipo: "classificado", sinal: null, quadros: 40, duracaoMs: 1300, ms: 1,
      candidatos: Array.from({ length: 4 }, () => ({ sinal: "A", probabilidade: 0.1 })),
    }, // mais de 3 candidatos
    { tipo: "classificado", sinal: null, candidatos: [], quadros: 40, duracaoMs: 1300, ms: -1 },
    { tipo: "classificado", sinal: null, candidatos: [], quadros: 40, duracaoMs: 1300, ms: 1, tensor: new Float32Array(1) },
    { tipo: "palpite", sinal: 3 },
    { tipo: "palpite", sinal: "A".repeat(65) },
    { tipo: "palpite" },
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

  it("a escolha do servidor e a resposta da renovação só como booleano", () => {
    expect(lerParaWorker({ tipo: "servidor", usar: false })).toEqual({ tipo: "servidor", usar: false });
    expect(lerParaWorker({ tipo: "renovado", ok: true })).toEqual({ tipo: "renovado", ok: true });
    expect(lerParaWorker({ tipo: "servidor", usar: "sim" })).toBeNull();
    expect(lerParaWorker({ tipo: "servidor", usar: true, url: "wss://evil.example" })).toBeNull();
    expect(lerParaWorker({ tipo: "renovado" })).toBeNull();
    expect(lerParaWorker({ tipo: "renovado", ok: 1 })).toBeNull();
  });

  it("pesos só como ArrayBuffer, não vazio e dentro do teto", () => {
    const dados = new ArrayBuffer(16);
    expect(lerParaWorker({ tipo: "pesos", dados })).toEqual({ tipo: "pesos", dados });
    expect(lerParaWorker({ tipo: "pesos", dados: new Uint8Array(16) })).toBeNull();
    expect(lerParaWorker({ tipo: "pesos", dados: new ArrayBuffer(0) })).toBeNull();
    expect(lerParaWorker({ tipo: "pesos", dados: new ArrayBuffer(MAX_BYTES_PESOS + 1) })).toBeNull();
    expect(lerParaWorker({ tipo: "pesos", dados, url: "https://evil.example" })).toBeNull();
    expect(lerParaWorker({ tipo: "pesos", dados: "SGW1" })).toBeNull();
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
