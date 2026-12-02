// Mensagens entre a página e o worker dos sinais (docs/machine-learning.md): tipos fechados, conferidos
// dos dois lados antes de usar. Da página saem só quadros (ImageBitmap transferido); do worker saem só o
// estado da detecção e o tensor normalizado de cada sinal. Nenhuma imagem volta do worker.

import { C } from "./constantes";
import { N_ATRIBUTOS_TOTAL } from "./normalizar";

export const TAMANHO_TENSOR = C.n_quadros * N_ATRIBUTOS_TOTAL;
/** x e y dos 49 pontos de mãos e corpo de um quadro (NaN onde não houve detecção), só para desenhar na
 * tela. Ficam na memória da página; nunca vão para o servidor. Do rosto, nenhum ponto. */
export const TAMANHO_PONTOS = C.n_pontos * 2;
const MAX_LADO = 4096;

export type ParaWorker =
  | { tipo: "iniciar" }
  | { tipo: "quadro"; imagem: ImageBitmap; tMs: number }
  | { tipo: "parar" };

export type DoWorker =
  | { tipo: "pronto" }
  | { tipo: "erro"; motivo: "modelo" | "carregar" | "quadro" }
  | {
      tipo: "processado";
      maos: boolean;
      corpo: boolean;
      bracos: boolean;
      rosto: boolean;
      pontos: Float32Array;
      /** Os 3 ângulos da cabeça em graus (NaN sem rosto); só para mostrar na tela, nunca enviados. */
      cabeca: Float32Array;
      /** Quadrado da cabeça analisada: x0, y0, lado na largura e lado na altura, de 0 a 1 (NaN sem recorte). */
      recorte: Float32Array;
    }
  | { tipo: "sinal"; tensor: Float32Array; quadros: number; duracaoMs: number }
  | { tipo: "descartado"; motivo: "curta" | "qualidade" };

function objeto(x: unknown): x is Record<string, unknown> {
  return typeof x === "object" && x !== null && !Array.isArray(x);
}

function chaves(x: Record<string, unknown>, esperadas: readonly string[]): boolean {
  const k = Object.keys(x);
  return k.length === esperadas.length && esperadas.every((e) => k.includes(e));
}

/** Coordenadas da imagem (0 a 1, com folga para fora do quadro) ou NaN. */
function pontosValidos(p: unknown): p is Float32Array {
  return p instanceof Float32Array && p.length === TAMANHO_PONTOS && p.every((v) => Number.isNaN(v) || (v > -2 && v < 3));
}

function numeros(v: unknown, n: number, limite: number): v is Float32Array {
  return v instanceof Float32Array && v.length === n && v.every((x) => Number.isNaN(x) || Math.abs(x) <= limite);
}

/** Confere uma mensagem recebida pelo worker. */
export function lerParaWorker(x: unknown): ParaWorker | null {
  if (!objeto(x)) return null;
  if ((x.tipo === "iniciar" || x.tipo === "parar") && chaves(x, ["tipo"])) return { tipo: x.tipo };
  if (x.tipo === "quadro" && chaves(x, ["tipo", "imagem", "tMs"])) {
    const { imagem, tMs } = x;
    if (typeof ImageBitmap === "undefined" || !(imagem instanceof ImageBitmap)) return null;
    if (typeof tMs !== "number" || !Number.isFinite(tMs) || tMs < 0) return null;
    if (imagem.width < 1 || imagem.height < 1 || imagem.width > MAX_LADO || imagem.height > MAX_LADO) return null;
    return { tipo: "quadro", imagem, tMs };
  }
  return null;
}

/** Confere uma mensagem recebida pela página. */
export function lerDoWorker(x: unknown): DoWorker | null {
  if (!objeto(x)) return null;
  switch (x.tipo) {
    case "pronto":
      return chaves(x, ["tipo"]) ? { tipo: "pronto" } : null;
    case "erro":
      return chaves(x, ["tipo", "motivo"]) && (x.motivo === "modelo" || x.motivo === "carregar" || x.motivo === "quadro")
        ? { tipo: "erro", motivo: x.motivo }
        : null;
    case "processado": {
      const { maos, corpo, bracos, rosto, pontos, cabeca, recorte } = x;
      return chaves(x, ["tipo", "maos", "corpo", "bracos", "rosto", "pontos", "cabeca", "recorte"]) &&
        typeof maos === "boolean" &&
        typeof corpo === "boolean" &&
        typeof bracos === "boolean" &&
        typeof rosto === "boolean" &&
        pontosValidos(pontos) &&
        numeros(cabeca, 3, 180) &&
        numeros(recorte, 4, 5)
        ? { tipo: "processado", maos, corpo, bracos, rosto, pontos, cabeca, recorte }
        : null;
    }
    case "sinal": {
      const { tensor, quadros, duracaoMs } = x;
      return chaves(x, ["tipo", "tensor", "quadros", "duracaoMs"]) &&
        tensor instanceof Float32Array &&
        tensor.length === TAMANHO_TENSOR &&
        tensor.every(Number.isFinite) &&
        typeof quadros === "number" &&
        Number.isInteger(quadros) &&
        quadros > 0 &&
        quadros <= 10_000 &&
        typeof duracaoMs === "number" &&
        duracaoMs >= 0 &&
        duracaoMs <= 60_000
        ? { tipo: "sinal", tensor, quadros, duracaoMs }
        : null;
    }
    case "descartado":
      return chaves(x, ["tipo", "motivo"]) && (x.motivo === "curta" || x.motivo === "qualidade")
        ? { tipo: "descartado", motivo: x.motivo }
        : null;
    default:
      return null;
  }
}
