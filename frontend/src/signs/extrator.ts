// Porte das partes do extrator v4 (training/src/treino/landmarks.py) que não dependem do MediaPipe:
// montar_quadro, recorte_cabeca, blendshapes e cabeca. O worker (signs-worker.ts) chama o MediaPipe e
// passa os resultados para cá. Só saem x e y dos 49 pontos, os 52 blendshapes e os 3 ângulos: a malha do
// rosto, a matriz e a translação ficam no worker e são descartadas.

import { C } from "./constantes";
import { angulos } from "./normalizar";

export interface Ponto {
  x: number;
  y: number;
}
export interface Categoria {
  score: number;
  categoryName: string;
}
export interface ResultadoMaos {
  landmarks: Ponto[][];
  handedness: Categoria[][];
}
export interface ResultadoPose {
  landmarks: Ponto[][];
}
export interface Matriz {
  rows: number;
  columns: number;
  data: number[];
}
export interface ResultadoRosto {
  faceBlendshapes: { categories: Categoria[] }[];
  facialTransformationMatrixes?: Matriz[];
}

const NP = C.n_pontos;

/** Resultado do MediaPipe → (49 × 2) x, y; NaN onde não houve detecção. Como o montar_quadro. */
export function montarQuadro(maos: ResultadoMaos, pose: ResultadoPose): Float64Array {
  const out = new Float64Array(NP * 2).fill(Number.NaN);
  const corpo = pose.landmarks[0];
  if (corpo !== undefined) {
    C.pose_idx.forEach((i, k) => {
      const p = corpo[i];
      if (p !== undefined) {
        out[2 * k] = p.x;
        out[2 * k + 1] = p.y;
      }
    });
  }
  // Lado pela classificação do MediaPipe. Duas mãos com o mesmo lado: a de menor confiança vai para o
  // outro lado, se ele estiver livre.
  const encontradas = maos.landmarks
    .map((lm, i) => ({ lm, cat: maos.handedness[i]?.[0] }))
    .filter((m): m is { lm: Ponto[]; cat: Categoria } => m.cat !== undefined)
    .sort((a, b) => b.cat.score - a.cat.score);
  const livres = new Map<string, number>([
    ["Left", C.mao_esq[0]],
    ["Right", C.mao_dir[0]],
  ]);
  for (const { lm, cat } of encontradas) {
    let inicio = livres.get(cat.categoryName);
    if (inicio !== undefined) {
      livres.delete(cat.categoryName);
    } else {
      const proximo = livres.entries().next();
      if (proximo.done) continue;
      const [lado, livre] = proximo.value;
      livres.delete(lado);
      inicio = livre;
    }
    lm.slice(0, C.mao_esq[1] - C.mao_esq[0]).forEach((p, k) => {
      out[2 * (inicio + k)] = p.x;
      out[2 * (inicio + k) + 1] = p.y;
    });
  }
  return out;
}

export interface Recorte {
  x0: number;
  y0: number;
  lado: number;
}

/** Quadrado centrado no nariz, com lado de RECORTE_ROSTO × a distância entre os ombros (em pixels).
 * null sem pose, com recorte pequeno demais ou fora do quadro. Como o recorte_cabeca. */
export function recorteCabeca(largura: number, altura: number, pontos: Float64Array): Recorte | null {
  const g = (k: number, c: number) => pontos[2 * k + c] ?? Number.NaN;
  const nx = g(C.nariz, 0) * largura;
  const ny = g(C.nariz, 1) * altura;
  const dx = (g(C.ombro_esq, 0) - g(C.ombro_dir, 0)) * largura;
  const dy = (g(C.ombro_esq, 1) - g(C.ombro_dir, 1)) * altura;
  const ladoReal = C.recorte_rosto * Math.hypot(dx, dy);
  if (![nx, ny, ladoReal].every(Number.isFinite) || ladoReal < C.recorte_min_px) return null;
  const lado = arredondar(ladoReal);
  const x0 = arredondar(nx - lado / 2);
  const y0 = arredondar(ny - lado / 2);
  if (Math.min(largura, x0 + lado) <= Math.max(0, x0) || Math.min(altura, y0 + lado) <= Math.max(0, y0)) return null;
  return { x0, y0, lado };
}

/** round() do Python: metade para o par. */
export function arredondar(x: number): number {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

/** Os 52 blendshapes do primeiro rosto, na ordem do modelo (conferida pelo nome); NaN sem rosto. */
export function blendshapes(rosto: ResultadoRosto): Float64Array {
  const out = new Float64Array(C.n_blendshapes).fill(Number.NaN);
  const cats = rosto.faceBlendshapes[0]?.categories;
  if (cats === undefined) return out;
  if (cats.length !== C.n_blendshapes) throw new Error("o modelo do rosto devolveu outro número de blendshapes");
  cats.forEach((c, i) => {
    if (c.categoryName !== C.blendshapes[i]) throw new Error("blendshape fora da ordem esperada");
    out[i] = c.score;
  });
  return out;
}

/** Os 3 ângulos da cabeça em graus (NaN sem rosto). A matriz do JS vem por colunas (proto MatrixData). */
export function cabeca(rosto: ResultadoRosto): [number, number, number] {
  const m = rosto.facialTransformationMatrixes?.[0];
  if (rosto.faceBlendshapes.length === 0 || m === undefined || m.rows !== 4 || m.columns !== 4 || m.data.length !== 16) {
    return [Number.NaN, Number.NaN, Number.NaN];
  }
  const el = (i: number, j: number) => m.data[j * 4 + i] ?? Number.NaN;
  return angulos([el(0, 0), el(0, 1), el(0, 2), el(1, 0), el(1, 1), el(1, 2), el(2, 0), el(2, 1), el(2, 2)]);
}
