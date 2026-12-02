import { describe, expect, it } from "vitest";

import { C } from "./constantes";
import { CORES, desenharPontos, type Pincel } from "./desenho";
import { TAMANHO_PONTOS } from "./mensagens";

function pincelFalso() {
  const linhas: string[] = [];
  const circulos: [number, number][] = [];
  const retangulos: [number, number, number, number][] = [];
  let ultimo: [number, number] = [0, 0];
  const p: Pincel & { limpo: number } = {
    limpo: 0,
    strokeStyle: "",
    fillStyle: "",
    lineWidth: 1,
    clearRect() {
      p.limpo++;
    },
    beginPath() {},
    moveTo(x, y) {
      ultimo = [x, y];
    },
    lineTo(x, y) {
      const cor = typeof p.strokeStyle === "string" ? p.strokeStyle : "";
      linhas.push(`${cor} ${ultimo.join(",")}->${String(x)},${String(y)}`);
    },
    arc(x, y) {
      circulos.push([x, y]);
    },
    stroke() {},
    fill() {},
    strokeRect(x, y, w, h) {
      retangulos.push([x, y, w, h]);
    },
    setLineDash() {},
  };
  return { p, linhas, circulos, retangulos };
}

describe("desenho dos pontos", () => {
  it("só mãos e corpo, em pixels, e nada onde não houve detecção", () => {
    const pontos = new Float32Array(TAMANHO_PONTOS).fill(Number.NaN);
    pontos.set([0.75, 0.5], 2 * C.ombro_esq);
    pontos.set([0.25, 0.5], 2 * C.ombro_dir);
    for (let i = 0; i < 21; i++) pontos.set([0.3 + i / 100, 0.4], 2 * (C.mao_dir[0] + i));
    const { p, linhas, circulos } = pincelFalso();
    desenharPontos(p, pontos, 640, 480);
    expect(p.limpo).toBe(1);
    expect(linhas).toContain(`${CORES.corpo} 480,240->160,240`); // linha entre os ombros
    expect(linhas.filter((l) => l.startsWith(CORES.maoDireita))).toHaveLength(21);
    expect(linhas.filter((l) => l.startsWith(CORES.maoEsquerda))).toHaveLength(0);
    expect(circulos).toHaveLength(2 + 21);
  });

  it("nenhum ponto detectado: só limpa", () => {
    const { p, linhas, circulos } = pincelFalso();
    desenharPontos(p, new Float32Array(TAMANHO_PONTOS).fill(Number.NaN), 640, 480);
    expect([p.limpo, linhas.length, circulos.length]).toEqual([1, 0, 0]);
  });
});

describe("quadrado da cabeça", () => {
  it("desenhado em pixels quando há recorte; nada sem recorte", () => {
    const vazio = new Float32Array(TAMANHO_PONTOS).fill(Number.NaN);
    const com = pincelFalso();
    desenharPontos(com.p, vazio, 640, 480, Float32Array.of(0.25, 0.5, 0.5, 0.25));
    expect(com.retangulos).toEqual([[160, 240, 320, 120]]);
    const sem = pincelFalso();
    desenharPontos(sem.p, vazio, 640, 480, Float32Array.of(Number.NaN, Number.NaN, Number.NaN, Number.NaN));
    expect(sem.retangulos).toEqual([]);
  });
});
