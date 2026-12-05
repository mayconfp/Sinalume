// Protocolo do /signs/ao-vivo (docs/balanceamento.md): o mesmo layout do backend (ao_vivo.py) e a resposta
// conferida inteira antes de usar.
import { describe, expect, it } from "vitest";

import { CABECALHO, MAX_BYTES_QUADRO, TAMANHO_RESPOSTA, lerResposta, montarMensagem, tamanhoParaServidor } from "./aoVivo";

/** Uma resposta como a do servidor: SPF1, o tempo e 156 float32. */
function resposta(tMs: number, mudar?: (v: Float32Array) => void, magico = "SPF1"): ArrayBuffer {
  const v = new Float32Array(156).fill(Number.NaN);
  v[0] = 0.25;
  v[1] = 0.5;
  for (let i = 98; i < 150; i++) v[i] = (i - 98) / 51;
  v.set([10, -20, 30], 150);
  v.set([4, 5, Number.NaN], 153);
  mudar?.(v);
  const out = new ArrayBuffer(TAMANHO_RESPOSTA);
  const view = new DataView(out);
  for (let i = 0; i < magico.length; i++) view.setUint8(i, magico.charCodeAt(i));
  view.setFloat64(4, tMs, true);
  v.forEach((x, i) => {
    view.setFloat32(CABECALHO + 4 * i, x, true);
  });
  return out;
}

describe("quadro para o servidor", () => {
  it("reduz para no máximo 640 de lado e 640 × 480 pixels, com lados pares", () => {
    expect(tamanhoParaServidor(640, 480)).toEqual({ w: 640, h: 480 });
    expect(tamanhoParaServidor(480, 640)).toEqual({ w: 480, h: 640 });
    expect(tamanhoParaServidor(1280, 720)).toEqual({ w: 640, h: 360 });
    expect(tamanhoParaServidor(1920, 1920)).toEqual({ w: 554, h: 554 });
    const { w, h } = tamanhoParaServidor(4096, 3);
    expect(w).toBeLessThanOrEqual(640);
    expect(h).toBeGreaterThanOrEqual(16);
  });

  it("monta SQF1, o tempo em float64 e o JPEG", () => {
    const jpeg = Uint8Array.of(0xff, 0xd8, 0xff, 0xd9).buffer;
    const msg = montarMensagem(12.5, jpeg);
    expect(msg).not.toBeNull();
    const view = new DataView(msg ?? new ArrayBuffer(0));
    expect(String.fromCharCode(...new Uint8Array(msg ?? new ArrayBuffer(0), 0, 4))).toBe("SQF1");
    expect(view.getFloat64(4, true)).toBe(12.5);
    expect([...new Uint8Array(msg ?? new ArrayBuffer(0), CABECALHO)]).toEqual([0xff, 0xd8, 0xff, 0xd9]);
  });

  it("JPEG acima do teto não vira mensagem; tempo inválido é erro", () => {
    expect(montarMensagem(1, new ArrayBuffer(MAX_BYTES_QUADRO - CABECALHO + 1))).toBeNull();
    expect(montarMensagem(1, new ArrayBuffer(MAX_BYTES_QUADRO - CABECALHO))).not.toBeNull();
    expect(() => montarMensagem(Number.NaN, new ArrayBuffer(4))).toThrow(RangeError);
    expect(() => montarMensagem(-1, new ArrayBuffer(4))).toThrow(RangeError);
  });
});

describe("resposta do servidor", () => {
  it("lê os números do quadro esperado", () => {
    const r = lerResposta(resposta(42.5), 42.5);
    expect(r).not.toBeNull();
    expect(r?.pontos.length).toBe(98);
    expect(r?.pontos[0]).toBe(0.25);
    expect(Number.isNaN(r?.pontos[2] ?? 0)).toBe(true);
    expect(r?.rosto.length).toBe(52);
    expect(r?.angulos).toEqual([10, -20, 30]);
    expect([...(r?.tempos ?? [])].slice(0, 2)).toEqual([4, 5]);
  });

  it("recusa outro quadro, outro formato ou outro tamanho", () => {
    expect(lerResposta(resposta(42.5), 43)).toBeNull();
    expect(lerResposta(resposta(1, undefined, "SQF1"), 1)).toBeNull();
    expect(lerResposta(resposta(1).slice(0, TAMANHO_RESPOSTA - 4), 1)).toBeNull();
    const maior = new Uint8Array(TAMANHO_RESPOSTA + 4);
    maior.set(new Uint8Array(resposta(1)));
    expect(lerResposta(maior.buffer, 1)).toBeNull();
    expect(lerResposta("SPF1", 1)).toBeNull();
    expect(lerResposta(new Blob([resposta(1)]), 1)).toBeNull();
    expect(lerResposta(new Float32Array(resposta(1)), 1)).toBeNull();
  });

  it("recusa valores fora da faixa", () => {
    const casos: ((v: Float32Array) => void)[] = [
      (v) => (v[0] = 5), // ponto muito fora do quadro
      (v) => (v[0] = Number.POSITIVE_INFINITY),
      (v) => (v[100] = 1.5), // blendshape acima de 1
      (v) => (v[150] = 400), // ângulo impossível
      (v) => (v[153] = -1), // tempo negativo
      (v) => (v[154] = 1e9),
    ];
    for (const mudar of casos) expect(lerResposta(resposta(1, mudar), 1)).toBeNull();
  });
});
