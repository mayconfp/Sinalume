// @vitest-environment node
/**
 * Guarda do design (docs/architecture.md):
 * - cada par de texto e fundo passa no contraste da WCAG AA, nos dois temas;
 * - nenhuma transição passa de 300 ms;
 * - animação em laço só para estado (carregando, gravando), e o CSS dela tem a regra de movimento
 *   reduzido.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const SRC = fileURLToPath(new URL("../src", import.meta.url));

function cssDe(pasta) {
  return readdirSync(pasta, { withFileTypes: true }).flatMap((item) => {
    const caminho = join(pasta, item.name);
    if (item.isDirectory()) return cssDe(caminho);
    return item.name.endsWith(".css") ? [[relative(SRC, caminho), readFileSync(caminho, "utf-8")]] : [];
  });
}

const todosOsCss = cssDe(SRC);
const tokensCss = readFileSync(join(SRC, "styles", "tokens.css"), "utf-8");

function declaracoes(bloco) {
  const mapa = new Map();
  for (const [, nome, valor] of bloco.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/g)) {
    if (nome !== undefined && valor !== undefined) mapa.set(nome, valor.trim());
  }
  return mapa;
}

function tema(escuro) {
  const claro = declaracoes(tokensCss.split("@media")[0] ?? "");
  if (!escuro) return claro;
  const bloco = tokensCss.split("@media (prefers-color-scheme: dark)")[1] ?? "";
  return new Map([...claro, ...declaracoes(bloco)]);
}

function cor(mapa, nome) {
  let valor = mapa.get(nome);
  for (let i = 0; valor?.startsWith("var(") === true && i < 5; i++) valor = mapa.get(valor.slice(4, -1));
  if (valor === undefined || !/^#[0-9a-f]{6}$/i.test(valor)) throw new Error(`${nome} não é uma cor hexadecimal: ${valor}`);
  return valor;
}

function luminancia(hex) {
  const canal = (i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * canal(1) + 0.7152 * canal(3) + 0.0722 * canal(5);
}

function contraste(a, b) {
  const [maior, menor] = [luminancia(a), luminancia(b)].sort((x, y) => y - x);
  return (maior + 0.05) / (menor + 0.05);
}

// [texto, fundo, mínimo]: 4,5 para texto; 3 para borda de campo e ícone.
const PARES = [
  ["--texto", "--fundo", 4.5],
  ["--texto", "--superficie", 4.5],
  ["--texto", "--superficie-funda", 4.5],
  ["--texto-2", "--fundo", 4.5],
  ["--texto-2", "--superficie", 4.5],
  ["--texto-2", "--superficie-funda", 4.5],
  ["--acao", "--fundo", 4.5],
  ["--acao", "--superficie", 4.5],
  ["--acao-texto", "--acao", 4.5],
  ["--acao-texto", "--acao-forte", 4.5],
  ["--texto", "--acao-suave", 4.5],
  ["--acao", "--acao-suave", 3],
  ["--alerta", "--fundo", 4.5],
  ["--alerta", "--superficie", 4.5],
  ["--alerta-texto", "--alerta", 4.5],
  ["--borda", "--superficie", 3],
  ["--borda", "--fundo", 3],
  ["--palco-texto", "--palco", 4.5],
  ["--anil-claro", "--palco", 4.5],
  ["--lume", "--palco", 3],
];

describe.each([
  ["claro", false],
  ["escuro", true],
])("tema %s", (_nome, escuro) => {
  const mapa = tema(escuro);
  it.each(PARES)("%s sobre %s passa de %d:1", (texto, fundo, minimo) => {
    expect(contraste(cor(mapa, texto), cor(mapa, fundo))).toBeGreaterThanOrEqual(minimo);
  });

  it("o foco aparece sobre o fundo e sobre a superfície (3:1)", () => {
    for (const fundo of ["--fundo", "--superficie"]) {
      expect(contraste(cor(mapa, "--foco"), cor(mapa, fundo))).toBeGreaterThanOrEqual(3);
    }
  });
});

function duracoesEmMs(valor) {
  return [...valor.matchAll(/(\d*\.?\d+)(ms|s)\b/g)].map(([, n, u]) => Number(n) * (u === "s" ? 1000 : 1));
}

describe("movimento", () => {
  const arquivos = todosOsCss;

  it("acha os CSS do app", () => {
    expect(arquivos.length).toBeGreaterThan(10);
  });

  it.each(arquivos)("%s: transição e animação de uma vez só têm até 300 ms", (_arquivo, css) => {
    const semReducao = css.replace(/@media \(prefers-reduced-motion: reduce\)\s*\{[\s\S]*?\n\}/g, "");
    for (const [, valor] of semReducao.matchAll(/(?:transition|animation)(?:-duration)?\s*:\s*([^;]+);/g)) {
      if (valor === undefined || valor.includes("infinite")) continue;
      for (const ms of duracoesEmMs(valor)) expect(ms, valor).toBeLessThanOrEqual(300);
    }
  });

  it.each(arquivos.filter(([, css]) => css.includes("infinite")))(
    "%s: animação em laço some com o movimento reduzido",
    (_arquivo, css) => {
      expect(css).toContain("prefers-reduced-motion: reduce");
    },
  );

  it("os tempos dos tokens ficam até 300 ms", () => {
    const mapa = tema(false);
    for (const nome of ["--tempo-curto", "--tempo-medio", "--tempo-halo"]) {
      expect(duracoesEmMs(mapa.get(nome) ?? "")[0]).toBeLessThanOrEqual(300);
    }
  });
});
