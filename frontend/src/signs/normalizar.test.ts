// Paridade com o Python: as saídas do normalizar.py e do angulos() para sequências sintéticas
// (__fixtures__/normalizar.json, gerado por `python -m treino.fixtures_normalizar`).
import { describe, expect, it } from "vitest";

import { z } from "../lib/zod";
import fixtureTexto from "./__fixtures__/normalizar.json?raw";
import { C } from "./constantes";
import { angulos, N_ATRIBUTOS_TOTAL, normalizar, SequenciaVazia, type Janela } from "./normalizar";

const Valor = z.number().nullable();
const Fixture = z.object({
  casos: z.array(
    z.object({
      nome: z.string(),
      largura: z.number().int().positive(),
      altura: z.number().int().positive(),
      tempo_ms: z.array(z.number()),
      pontos: z.array(z.array(z.array(Valor))),
      rosto: z.array(z.array(Valor)),
      cabeca: z.array(z.array(Valor)),
      saida: z.array(z.array(z.number())),
    }),
  ),
  angulos: z.array(z.object({ r: z.array(z.number()), angulos: z.array(Valor) })),
});

const fixture = Fixture.parse(JSON.parse(fixtureTexto));
const TOLERANCIA = 1e-5;

function plano(valores: unknown[]): Float64Array {
  return Float64Array.from(valores.flat(3) as (number | null)[], (x) => x ?? Number.NaN);
}

function janela(c: (typeof fixture.casos)[number]): Janela {
  return {
    largura: c.largura,
    altura: c.altura,
    tempoMs: c.tempo_ms,
    pontos: plano(c.pontos),
    rosto: plano(c.rosto),
    cabeca: plano(c.cabeca),
  };
}

describe("normalizar.ts × normalizar.py", () => {
  it("o fixture cobre os casos previstos no plano", () => {
    expect(fixture.casos.map((c) => c.nome)).toEqual(
      expect.arrayContaining([
        "maos_trocadas",
        "mao_em_repouso",
        "sem_corpo",
        "sem_maos",
        "um_quadro",
        "sem_rosto",
        "15fps",
        "60fps",
        "tempo_irregular",
      ]),
    );
    expect(N_ATRIBUTOS_TOTAL).toBe(178);
  });

  it.each(fixture.casos.map((c) => [c.nome, c] as const))("%s", (_nome, c) => {
    const saida = normalizar(janela(c));
    const esperado = c.saida.flat();
    expect(saida.length).toBe(C.n_quadros * N_ATRIBUTOS_TOTAL);
    expect(esperado.length).toBe(saida.length);
    let pior = 0;
    saida.forEach((valor, i) => {
      const e = esperado[i] ?? Number.NaN;
      pior = Math.max(pior, Math.abs(valor - e) / Math.max(1, Math.abs(e)));
    });
    expect(pior).toBeLessThan(TOLERANCIA);
  });

  it.each(fixture.angulos.map((a, i) => [i, a] as const))("ângulos da matriz %i", (_i, a) => {
    const r = angulos(a.r);
    a.angulos.forEach((e, k) => {
      if (e === null) expect(Number.isNaN(r[k])).toBe(true);
      else expect(Math.abs((r[k] ?? Number.NaN) - e)).toBeLessThan(1e-4);
    });
  });
});

describe("entrada inválida", () => {
  const base = fixture.casos[0];
  if (base === undefined) throw new Error("fixture vazio");

  it("sem quadros", () => {
    expect(() =>
      normalizar({ ...janela(base), tempoMs: [], pontos: new Float64Array(), rosto: new Float64Array(), cabeca: new Float64Array() }),
    ).toThrow(SequenciaVazia);
  });

  it("tempo que não cresce", () => {
    const j = janela(base);
    const tempo = [...j.tempoMs];
    tempo[3] = tempo[2] ?? 0;
    expect(() => normalizar({ ...j, tempoMs: tempo })).toThrow(SequenciaVazia);
  });

  it("pontos sem um valor por quadro", () => {
    const j = janela(base);
    expect(() => normalizar({ ...j, pontos: j.pontos.subarray(2) })).toThrow(SequenciaVazia);
  });

  it("rosto sem um valor por quadro", () => {
    const j = janela(base);
    expect(() => normalizar({ ...j, rosto: j.rosto.subarray(1) })).toThrow(SequenciaVazia);
  });

  it("a saída é sempre finita", () => {
    for (const c of fixture.casos) expect(normalizar(janela(c)).every(Number.isFinite)).toBe(true);
  });
});
