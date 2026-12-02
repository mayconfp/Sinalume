import { describe, expect, it } from "vitest";

import { C } from "./constantes";
import { arredondar, blendshapes, cabeca, montarQuadro, recorteCabeca, type Ponto, type ResultadoRosto } from "./extrator";

const mao = (x: number): Ponto[] => Array.from({ length: 21 }, (_, i) => ({ x: x + i / 1000, y: 0.5 }));
const corpo = (): Ponto[] => Array.from({ length: 33 }, (_, i) => ({ x: i / 100, y: i / 200 }));
const x = (q: Float64Array, k: number) => q[2 * k];

describe("montarQuadro (montar_quadro do treino)", () => {
  it("pose pelos índices do treino e mãos pelo lado", () => {
    const q = montarQuadro(
      { landmarks: [mao(0.1), mao(0.7)], handedness: [[{ score: 0.9, categoryName: "Left" }], [{ score: 0.8, categoryName: "Right" }]] },
      { landmarks: [corpo()] },
    );
    C.pose_idx.forEach((i, k) => {
      expect(x(q, k)).toBeCloseTo(i / 100);
    });
    expect(x(q, C.mao_esq[0])).toBeCloseTo(0.1);
    expect(x(q, C.mao_dir[0])).toBeCloseTo(0.7);
  });

  it("duas mãos do mesmo lado: a de menor confiança vai para o outro", () => {
    const q = montarQuadro(
      { landmarks: [mao(0.1), mao(0.7)], handedness: [[{ score: 0.6, categoryName: "Left" }], [{ score: 0.95, categoryName: "Left" }]] },
      { landmarks: [] },
    );
    expect(x(q, C.mao_esq[0])).toBeCloseTo(0.7);
    expect(x(q, C.mao_dir[0])).toBeCloseTo(0.1);
    expect(Number.isNaN(x(q, C.ombro_esq) ?? 0)).toBe(true); // sem pose: NaN
  });

  it("nada detectado: tudo NaN", () => {
    expect(montarQuadro({ landmarks: [], handedness: [] }, { landmarks: [] }).every(Number.isNaN)).toBe(true);
  });
});

describe("recorteCabeca (recorte_cabeca do treino)", () => {
  const pontos = (nariz: [number, number], ombros: [number, number] = [0.4, 0.6], y = 0.6) => {
    const p = new Float64Array(C.n_pontos * 2).fill(Number.NaN);
    p.set(nariz, 2 * C.nariz);
    p.set([ombros[0], y], 2 * C.ombro_esq);
    p.set([ombros[1], y], 2 * C.ombro_dir);
    return p;
  };

  it("centrado no nariz, lado proporcional aos ombros", () => {
    const r = recorteCabeca(200, 100, pontos([0.5, 0.4]));
    expect(r).toEqual({ x0: 50, y0: -10, lado: 100 }); // ombros a 40 px; 2,5 × 40 = 100
  });

  it.each([
    ["sem pose", pontos([Number.NaN, Number.NaN])],
    ["recorte pequeno demais", pontos([0.5, 0.4], [0.5, 0.51])],
    ["fora do quadro", pontos([5, 5])],
  ])("%s: sem recorte", (_nome, p) => {
    expect(recorteCabeca(200, 100, p)).toBeNull();
  });

  it("arredonda como o round() do Python (metade para o par)", () => {
    expect([0.5, 1.5, 2.5, -0.5, -1.5, -2.5, 2.4, 2.6].map(arredondar)).toEqual([0, 2, 2, -0, -2, -2, 2, 3]);
  });
});

describe("blendshapes e ângulos", () => {
  const rosto = (nomes: readonly string[]): ResultadoRosto => ({
    faceBlendshapes: [{ categories: nomes.map((n, i) => ({ categoryName: n, score: i / 100 })) }],
  });

  it("os 52 na ordem do modelo", () => {
    const b = blendshapes(rosto(C.blendshapes));
    expect(b.length).toBe(52);
    expect(b[25]).toBeCloseTo(0.25);
  });

  it("ordem diferente ou número diferente: erro", () => {
    expect(() => blendshapes(rosto([...C.blendshapes].reverse()))).toThrow();
    expect(() => blendshapes(rosto(C.blendshapes.slice(1)))).toThrow();
  });

  it("sem rosto: NaN", () => {
    expect(blendshapes({ faceBlendshapes: [] }).every(Number.isNaN)).toBe(true);
    expect(cabeca({ faceBlendshapes: [] }).every(Number.isNaN)).toBe(true);
  });

  it("matriz 4 × 4 lida por colunas; a translação não entra", () => {
    // Rotação de 30° em torno de z (rolagem) e translação qualquer, em ordem de colunas
    const c = Math.cos(Math.PI / 6);
    const s = Math.sin(Math.PI / 6);
    const porLinhas = [
      [c, -s, 0, 5],
      [s, c, 0, -3],
      [0, 0, 1, -40],
      [0, 0, 0, 1],
    ];
    const data = [0, 1, 2, 3].flatMap((j) => porLinhas.map((linha) => linha[j] ?? 0));
    const [guinada, arfagem, rolagem] = cabeca({ ...rosto(C.blendshapes), facialTransformationMatrixes: [{ rows: 4, columns: 4, data }] });
    expect(guinada).toBeCloseTo(0, 4);
    expect(arfagem).toBeCloseTo(0, 4);
    expect(rolagem).toBeCloseTo(30, 3);
  });
});
