import { describe, expect, it } from "vitest";

import { C } from "./constantes";
import { Segmentador, type Quadro } from "./recorte";

const W = 1280;
const H = 720;

/** Um quadro com ombros; mão direita ativa (alta e se mexendo), em repouso (lá embaixo, parada) ou ausente. */
function quadro(tMs: number, mao: "ativa" | "repouso" | "nenhuma", corpo = true): Quadro {
  const p = new Float64Array(C.n_pontos * 2).fill(Number.NaN);
  if (corpo) {
    p.set([0.5, 0.3], 2 * C.nariz);
    p.set([0.6, 0.5], 2 * C.ombro_esq);
    p.set([0.4, 0.5], 2 * C.ombro_dir);
    p.set([0.4, 0.9], 2 * C.pulso_dir);
    p.set([0.6, 0.9], 2 * C.pulso_esq);
  }
  if (mao !== "nenhuma") {
    // Repouso: pulso a ~2 larguras de ombro abaixo dos ombros (o limite é 1,45) e parado.
    const y = mao === "ativa" ? 0.45 + 0.05 * Math.sin(tMs / 80) : 1.2;
    const xm = 0.4 + (mao === "ativa" ? 0.03 * Math.cos(tMs / 70) : 0);
    for (let i = 0; i < 21; i++) p.set([xm + i / 1000, y], 2 * (C.mao_dir[0] + i));
    if (corpo) p.set([xm, y], 2 * C.pulso_dir);
  }
  return { tMs, pontos: p, rosto: new Float64Array(52).fill(0.1), cabeca: new Float64Array(3) };
}

function rodar(seg: Segmentador, de: number, ate: number, mao: "ativa" | "repouso" | "nenhuma", corpo = true) {
  const eventos = [];
  for (let t = de; t < ate; t += 33) {
    const e = seg.adicionar(quadro(t, mao, corpo));
    if (e !== null) eventos.push(e);
  }
  return eventos;
}

describe("Segmentador (recorte do sinal ao vivo)", () => {
  it("repouso, sinal, repouso: uma janela com as folgas", () => {
    const seg = new Segmentador(W, H);
    expect(rodar(seg, 0, 1000, "repouso")).toEqual([]);
    expect(rodar(seg, 1000, 2000, "ativa")).toEqual([]);
    const eventos = rodar(seg, 2000, 3000, "repouso");
    expect(eventos).toHaveLength(1);
    const e = eventos[0];
    if (e?.tipo !== "janela") throw new Error("esperava uma janela");
    const t = e.janela.tempoMs;
    expect(t[0]).toBeGreaterThanOrEqual(1000 - C.ao_vivo.folga_s * 1000 - 33);
    expect(t[0]).toBeLessThan(1000);
    // A mão descendo para o repouso ainda se mexe por alguns quadros: faz parte do fim do sinal.
    expect(t.at(-1)).toBeLessThanOrEqual(2000 + C.ao_vivo.folga_s * 1000 + 5 * 33);
    expect(e.janela.pontos.length).toBe(t.length * C.n_pontos * 2);
    expect(e.janela.rosto.length).toBe(t.length * 52);
  });

  it("sinal mais longo que max_s é cortado", () => {
    const seg = new Segmentador(W, H);
    const eventos = rodar(seg, 0, (C.ao_vivo.max_s + 1) * 1000, "ativa");
    expect(eventos.length).toBeGreaterThanOrEqual(1);
    expect(eventos[0]?.tipo).toBe("janela");
  });

  it("gesto curto demais é descartado", () => {
    const seg = new Segmentador(W, H);
    rodar(seg, 0, 500, "nenhuma");
    rodar(seg, 500, 560, "ativa"); // a mão aparece por 2 quadros e some
    expect(rodar(seg, 560, 1500, "nenhuma")).toEqual([{ tipo: "descartada", motivo: "curta" }]);
  });

  it("sem corpo visível na maior parte: descartado por qualidade", () => {
    const seg = new Segmentador(W, H);
    rodar(seg, 0, 300, "nenhuma", false);
    rodar(seg, 300, 1300, "ativa", false);
    expect(rodar(seg, 1300, 2000, "nenhuma", false)).toEqual([{ tipo: "descartada", motivo: "qualidade" }]);
  });

  it("parcial: null fora do sinal; durante, a janela até agora com a folga, sem mudar o estado", () => {
    const seg = new Segmentador(W, H);
    rodar(seg, 0, 1000, "repouso");
    expect(seg.parcial()).toBeNull();
    rodar(seg, 1000, 1500, "ativa");
    const parcial = seg.parcial();
    if (parcial === null) throw new Error("esperava a janela parcial");
    expect(parcial.tempoMs[0]).toBeGreaterThanOrEqual(1000 - C.ao_vivo.folga_s * 1000 - 33);
    expect(parcial.tempoMs.at(-1)).toBeGreaterThan(1400);
    expect(parcial.rosto.length).toBe(parcial.tempoMs.length * 52);
    // O sinal continua e termina normalmente depois do palpite
    rodar(seg, 1500, 2000, "ativa");
    const eventos = rodar(seg, 2000, 3000, "repouso");
    expect(eventos.map((e) => e.tipo)).toEqual(["janela"]);
    expect(seg.parcial()).toBeNull();
  });

  it("tempo que não cresce é ignorado, e reiniciar esquece tudo", () => {
    const seg = new Segmentador(W, H);
    rodar(seg, 0, 600, "ativa");
    expect(seg.adicionar(quadro(10, "ativa"))).toBeNull();
    seg.reiniciar();
    expect(rodar(seg, 1000, 2000, "repouso")).toEqual([]);
  });
});
