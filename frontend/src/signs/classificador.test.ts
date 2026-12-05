// Paridade com o numpy (e o torch) e o leitor estrito do SGW1 (docs/machine-learning.md). O fixture é
// gerado por `uv run python -m scripts.exportar_pesos_web` a partir do modelo pequeno de pesos aleatórios
// do backend; o backend confere que os arquivos versionados são o que o gerador produz.
import { describe, expect, it } from "vitest";

import { z } from "../lib/zod";
import { ErroPesos, lerPesos, type Formato } from "./classificador";
import fixtureTexto from "./__fixtures__/pesos-fixture.json?raw";

const Fixture = z.object({
  sgw1_base64: z.string(),
  forma: z.tuple([z.number().int(), z.number().int(), z.number().int()]),
  x: z.array(z.number()),
  fusao: z.array(z.array(z.number())),
  previsoes: z.array(
    z.object({ sinal: z.string().nullable(), top: z.array(z.tuple([z.string(), z.number()])) }),
  ),
});
const fixture = Fixture.parse(JSON.parse(fixtureTexto));
const [N, T, F] = fixture.forma;
const FORMATO: Formato = { versaoNormalizacao: 3, versaoRosto: 2, nQuadros: T, nAtributosMaos: 101, nAtributos: F };

function original(): ArrayBuffer {
  const bytes = Uint8Array.from(atob(fixture.sgw1_base64), (c) => c.charCodeAt(0));
  return bytes.buffer;
}

function janela(i: number): Float32Array {
  return Float32Array.from(fixture.x.slice(i * T * F, (i + 1) * T * F));
}

/** Partes do arquivo: o JSON e os pesos, para montar variações adulteradas. */
function partes(dados: ArrayBuffer): { meta: Record<string, unknown>; pesos: Uint8Array } {
  const view = new DataView(dados);
  const n = view.getUint32(12, true);
  const meta = z.record(z.string(), z.unknown()).parse(JSON.parse(new TextDecoder().decode(new Uint8Array(dados, 16, n))));
  const inicio = 16 + n + ((4 - ((16 + n) % 4)) % 4);
  return { meta, pesos: new Uint8Array(dados.slice(inicio)) };
}

function montar(meta: unknown, pesos: Uint8Array, cabecalho = original().slice(0, 12)): ArrayBuffer {
  const texto = new TextEncoder().encode(JSON.stringify(meta));
  const folga = (4 - ((16 + texto.length) % 4)) % 4;
  const out = new Uint8Array(16 + texto.length + folga + pesos.length);
  out.set(new Uint8Array(cabecalho), 0);
  new DataView(out.buffer).setUint32(12, texto.length, true);
  out.set(texto, 16);
  out.set(pesos, 16 + texto.length + folga);
  return out.buffer;
}

describe("classificador no aparelho", () => {
  it("bate com o numpy e o torch nas probabilidades da fusão", () => {
    const modelo = lerPesos(original(), FORMATO);
    for (let i = 0; i < N; i++) {
      const p = modelo.proba(janela(i));
      const esperado = fixture.fusao[i] ?? [];
      expect(p.length).toBe(esperado.length);
      p.forEach((v, j) => {
        expect(Math.abs(v - (esperado[j] ?? Number.NaN))).toBeLessThan(1e-5);
      });
    }
  });

  it("prevê igual ao backend: limite de confiança e os 3 mais prováveis sem o 'nenhum'", () => {
    const modelo = lerPesos(original(), FORMATO);
    for (let i = 0; i < N; i++) {
      const r = modelo.prever(janela(i));
      const esperado = fixture.previsoes[i];
      expect(r.sinal).toBe(esperado?.sinal);
      expect(r.candidatos.map((c) => c.sinal)).toEqual(esperado?.top.map(([s]) => s));
      r.candidatos.forEach((c, j) => {
        expect(Math.abs(c.probabilidade - (esperado?.top[j]?.[1] ?? Number.NaN))).toBeLessThan(1e-5);
      });
      expect(r.candidatos.some((c) => c.sinal === "_NENHUM")).toBe(false);
    }
  });

  it("recusa tensor de tamanho errado", () => {
    const modelo = lerPesos(original(), FORMATO);
    expect(() => modelo.prever(new Float32Array(10))).toThrow(RangeError);
  });
});

describe("leitor do SGW1 recusa arquivo adulterado", () => {
  const recusa = (dados: ArrayBuffer, formato: Formato = FORMATO) => {
    expect(() => lerPesos(dados, formato)).toThrow(ErroPesos);
  };

  it("mágico, versão do formato e versões da normalização, do rosto e dos quadros", () => {
    const outro = new Uint8Array(original());
    outro[0] = 0x58;
    recusa(outro.buffer);
    const versao = new Uint8Array(original());
    versao[4] = 2;
    recusa(versao.buffer);
    recusa(original(), { ...FORMATO, versaoNormalizacao: 4 });
    recusa(original(), { ...FORMATO, versaoRosto: 3 });
    recusa(original(), { ...FORMATO, nQuadros: 16 });
    recusa(original(), { ...FORMATO, nAtributos: 177 });
  });

  it("truncado, com byte a mais, vazio ou com cabeçalho JSON gigante", () => {
    recusa(original().slice(0, original().byteLength - 4));
    const maior = new Uint8Array(original().byteLength + 4);
    maior.set(new Uint8Array(original()));
    recusa(maior.buffer);
    recusa(new ArrayBuffer(0));
    const gigante = original();
    new DataView(gigante).setUint32(12, 0xffffffff, true);
    recusa(gigante);
  });

  it("JSON com campo a mais, arquitetura gigante, classes repetidas ou sem o 'nenhum'", () => {
    const { meta, pesos } = partes(original());
    const arq = z.record(z.string(), z.unknown()).parse(meta.maos);
    recusa(montar({ ...meta, extra: 1 }, pesos));
    recusa(montar({ ...meta, maos: { ...arq, oculto: 100_000 } }, pesos));
    recusa(montar({ ...meta, maos: { ...arq, camadas: 50 } }, pesos));
    recusa(montar({ ...meta, classes: ["A", "A", "B", "_NENHUM"] }, pesos));
    recusa(montar({ ...meta, nenhum: "OUTRO" }, pesos));
    recusa(montar({ ...meta, peso_rosto: 2 }, pesos));
    recusa(montar({ ...meta, classes: ["<img src=x onerror=alert(1)>".repeat(10), "_NENHUM"] }, pesos));
    expect(() => lerPesos(montar(meta, pesos), FORMATO)).not.toThrow(); // a montagem do teste está certa
  });

  it("peso NaN, infinito, enorme ou desvio zero", () => {
    const { meta, pesos } = partes(original());
    for (const valor of [Number.NaN, Number.POSITIVE_INFINITY, 1e9]) {
      const ruim = pesos.slice();
      new DataView(ruim.buffer).setFloat32(ruim.length - 4, valor, true);
      recusa(montar(meta, ruim));
    }
    const desvio = pesos.slice();
    new DataView(desvio.buffer).setFloat32(101 * 4, 0, true); // primeiro valor do desvio das mãos
    recusa(montar(meta, desvio));
  });

  it("JSON que não é UTF-8 válido", () => {
    const dados = new Uint8Array(original());
    dados[16] = 0xff;
    recusa(dados.buffer);
  });
});
