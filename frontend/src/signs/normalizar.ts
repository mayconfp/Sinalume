// Porte linha a linha de training/src/treino/normalizar.py (VERSAO_NORMALIZACAO 3, rosto v2) e do
// angulos() de landmarks.py. A paridade é conferida pelo normalizar.test.ts contra as saídas do Python
// (__fixtures__/normalizar.json, gerado por `python -m treino.fixtures_normalizar`).
//
// Layout dos dados (T quadros):
// - pontos: Float64Array de T × 49 × 2 (x e y da imagem, de 0 a 1; NaN onde não houve detecção);
// - rosto: Float64Array de T × 52 blendshapes; cabeca: Float64Array de T × 3 ângulos (NaN sem rosto).
// A profundidade z não entra na normalização, então nem chega aqui.

import { C } from "./constantes";

export class SequenciaVazia extends Error {
  constructor(motivo: string) {
    super(motivo);
    this.name = "SequenciaVazia";
  }
}

export interface Janela {
  largura: number;
  altura: number;
  tempoMs: readonly number[];
  pontos: Float64Array;
  rosto: Float64Array;
  cabeca: Float64Array;
}

const NP = C.n_pontos;
const PARTES: readonly (readonly [number, number])[] = [C.pose, C.mao_esq, C.mao_dir];
const MAOS: readonly number[] = [C.mao_esq[0], C.mao_dir[0]];
export const N_ATRIBUTOS_TOTAL = C.n_atributos + C.n_atributos_rosto;

function v(a: ArrayLike<number>, i: number): number {
  return a[i] ?? Number.NaN;
}

function ix(t: number, k: number, c: number): number {
  return (t * NP + k) * 2 + c;
}

function mediana(valores: number[]): number {
  if (valores.length === 0) return Number.NaN;
  const s = [...valores].sort((a, b) => a - b);
  const meio = s.length >> 1;
  return s.length % 2 === 1 ? v(s, meio) : (v(s, meio - 1) + v(s, meio)) / 2;
}

function norma(dx: number, dy: number): number {
  return Math.sqrt(dx * dx + dy * dy);
}

/** (T, 3): corpo, mão esquerda e mão direita detectados (todos os pontos da parte presentes). */
export function presenca(p: Float64Array, n: number): Uint8Array {
  const out = new Uint8Array(n * 3);
  for (let t = 0; t < n; t++) {
    PARTES.forEach(([ini, fim], j) => {
      let ok = 1;
      for (let k = ini; k < fim; k++) {
        if (Number.isNaN(v(p, ix(t, k, 0)))) {
          ok = 0;
          break;
        }
      }
      out[t * 3 + j] = ok;
    });
  }
  return out;
}

function segundos(n: number, tempoMs: readonly number[]): Float64Array {
  if (tempoMs.length !== n) throw new SequenciaVazia("tempo_ms precisa ter um valor por quadro");
  const t = Float64Array.from(tempoMs, (x) => x / 1000);
  for (let i = 1; i < n; i++) {
    if (!(v(t, i) - v(t, i - 1) > 0)) throw new SequenciaVazia("tempo_ms precisa ser estritamente crescente");
  }
  return t;
}

function proporcional(p: Float64Array, largura: number, altura: number): Float64Array {
  const xy = Float64Array.from(p);
  const f = largura / altura;
  for (let i = 0; i < xy.length; i += 2) xy[i] = v(xy, i) * f;
  return xy;
}

interface Ombros {
  cx: number;
  cy: number;
  escala: number;
}

function ombros(xy: Float64Array, n: number): Ombros | null {
  const cx: number[] = [];
  const cy: number[] = [];
  const dist: number[] = [];
  for (let t = 0; t < n; t++) {
    const ex = v(xy, ix(t, C.ombro_esq, 0));
    const ey = v(xy, ix(t, C.ombro_esq, 1));
    const dx = v(xy, ix(t, C.ombro_dir, 0));
    const dy = v(xy, ix(t, C.ombro_dir, 1));
    if ([ex, ey, dx, dy].some(Number.isNaN)) continue;
    cx.push((ex + dx) / 2);
    cy.push((ey + dy) / 2);
    dist.push(norma(ex - dx, ey - dy));
  }
  if (cx.length === 0) return null;
  const escala = mediana(dist);
  if (!Number.isFinite(escala) || escala < 1e-3) return null;
  return { cx: mediana(cx), cy: mediana(cy), escala };
}

function distancia(xy: Float64Array, t: number, a: number, b: number): number {
  const d = norma(v(xy, ix(t, a, 0)) - v(xy, ix(t, b, 0)), v(xy, ix(t, a, 1)) - v(xy, ix(t, b, 1)));
  return Number.isNaN(d) ? Number.POSITIVE_INFINITY : d;
}

function tem(xy: Float64Array, t: number, k: number): boolean {
  return !Number.isNaN(v(xy, ix(t, k, 0))) && !Number.isNaN(v(xy, ix(t, k, 1)));
}

/** Quadros em que as mãos do MediaPipe estão do lado errado do corpo. */
function trocarMaos(xy: Float64Array, n: number): Uint8Array {
  const out = new Uint8Array(n);
  const he = C.mao_esq[0];
  const hd = C.mao_dir[0];
  const pe = C.pulso_esq;
  const pd = C.pulso_dir;
  for (let t = 0; t < n; t++) {
    const corpo = tem(xy, t, pe) && tem(xy, t, pd);
    const temE = tem(xy, t, he);
    const temD = tem(xy, t, hd);
    if (!corpo) continue;
    const d = (a: number, b: number) => distancia(xy, t, a, b);
    let troca = false;
    if (temE && temD) troca = d(he, pd) + d(hd, pe) < d(he, pe) + d(hd, pd);
    else if (temE) troca = d(he, pd) < d(he, pe);
    else if (temD) troca = d(hd, pe) < d(hd, pd);
    out[t] = troca ? 1 : 0;
  }
  return out;
}

/** Mediana, numa janela de JANELA quadros, das velocidades entre quadros vizinhos (NaN sem nenhuma). */
export function velocidade(px: Float64Array, py: Float64Array, t: Float64Array): Float64Array {
  const n = px.length;
  const meia = C.janela >> 1;
  const porQuadro = new Float64Array(n).fill(Number.NaN);
  for (let i = 1; i < n; i++) {
    porQuadro[i] = norma(v(px, i) - v(px, i - 1), v(py, i) - v(py, i - 1)) / (v(t, i) - v(t, i - 1));
  }
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const vals: number[] = [];
    for (let j = i - meia; j <= i + meia; j++) {
      if (j >= 0 && j < n && !Number.isNaN(v(porQuadro, j))) vals.push(v(porQuadro, j));
    }
    out[i] = mediana(vals);
  }
  return out;
}

function trocarPontos(p: Float64Array, troca: Uint8Array, n: number): Float64Array {
  const out = Float64Array.from(p);
  const [e0, e1] = C.mao_esq;
  const d0 = C.mao_dir[0];
  for (let t = 0; t < n; t++) {
    if (!troca[t]) continue;
    for (let k = 0; k < e1 - e0; k++) {
      for (let c = 0; c < 2; c++) {
        out[ix(t, e0 + k, c)] = v(p, ix(t, d0 + k, c));
        out[ix(t, d0 + k, c)] = v(p, ix(t, e0 + k, c));
      }
    }
  }
  return out;
}

/** Cópia com as mãos atribuídas pela geometria e as mãos em repouso como ausentes (NaN). */
export function limpar(p: Float64Array, n: number, largura: number, altura: number, t: Float64Array): Float64Array {
  const trocado = trocarPontos(p, trocarMaos(proporcional(p, largura, altura), n), n);
  const xy = proporcional(trocado, largura, altura);
  const ref = ombros(xy, n);
  const out = Float64Array.from(trocado);
  if (ref === null) return out;
  MAOS.forEach((inicio, j) => {
    const px = new Float64Array(n);
    const py = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      px[i] = (v(xy, ix(i, inicio, 0)) - ref.cx) / ref.escala;
      py[i] = (v(xy, ix(i, inicio, 1)) - ref.cy) / ref.escala;
    }
    const vel = velocidade(px, py, t);
    const fim = j === 0 ? C.mao_esq[1] : C.mao_dir[1];
    for (let i = 0; i < n; i++) {
      // NaN compara como falso, como no numpy
      if (v(py, i) > C.limite_altura && v(vel, i) < C.limite_velocidade) {
        for (let k = inicio; k < fim; k++) {
          out[ix(i, k, 0)] = Number.NaN;
          out[ix(i, k, 1)] = Number.NaN;
        }
      }
    }
  });
  return out;
}

/** Do primeiro ao último quadro com alguma mão, com MARGEM de folga; sem mão, tudo. [início, fim). */
export function trechoComMaos(p: Float64Array, n: number): [number, number] {
  const pres = presenca(p, n);
  let primeiro = -1;
  let ultimo = -1;
  for (let t = 0; t < n; t++) {
    if (pres[t * 3 + 1] || pres[t * 3 + 2]) {
      if (primeiro < 0) primeiro = t;
      ultimo = t;
    }
  }
  if (primeiro < 0) return [0, n];
  return [Math.max(0, primeiro - C.margem), Math.min(n, ultimo + 1 + C.margem)];
}

/** Interpolação linear ao longo das linhas: (T × F) → (alvo × F). */
export function reamostrar(x: Float64Array, n: number, f: number, alvo: number): Float64Array {
  const out = new Float64Array(alvo * f);
  if (n === 1) {
    for (let i = 0; i < alvo; i++) out.set(x.subarray(0, f), i * f);
    return out;
  }
  const passo = (n - 1) / (alvo - 1);
  for (let i = 0; i < alvo; i++) {
    const pos = i === alvo - 1 ? n - 1 : i * passo; // como o np.linspace
    const lo = Math.floor(pos);
    const hi = Math.min(lo + 1, n - 1);
    const w = pos - lo;
    for (let c = 0; c < f; c++) out[i * f + c] = v(x, lo * f + c) * (1 - w) + v(x, hi * f + c) * w;
  }
  return out;
}

/** (T × 52) e (T × 3) → (T × 77): blendshapes e ângulos menos a mediana da janela, as derivadas e o indicador. */
export function atributosRosto(rosto: Float64Array, cabeca: Float64Array, n: number, t: Float64Array): Float64Array {
  const B = C.n_blendshapes;
  const A = C.n_angulos;
  const cols = C.blendshapes_rosto;
  const nb = cols.length;
  const ok = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    let bom = true;
    for (let k = 0; k < B && bom; k++) bom = !Number.isNaN(v(rosto, i * B + k));
    for (let k = 0; k < A && bom; k++) bom = !Number.isNaN(v(cabeca, i * A + k));
    ok[i] = bom ? 1 : 0;
  }
  const relativo = (valor: (i: number, c: number) => number, m: number): Float64Array => {
    const out = new Float64Array(n * m).fill(Number.NaN);
    for (let c = 0; c < m; c++) {
      const vals: number[] = [];
      for (let i = 0; i < n; i++) if (ok[i]) vals.push(valor(i, c));
      if (vals.length === 0) continue;
      const med = mediana(vals);
      for (let i = 0; i < n; i++) if (ok[i]) out[i * m + c] = valor(i, c) - med;
    }
    return out;
  };
  const derivada = (r: Float64Array, m: number): Float64Array => {
    const out = new Float64Array(n * m);
    for (let i = 1; i < n; i++) {
      const dt = v(t, i) - v(t, i - 1);
      for (let c = 0; c < m; c++) {
        const d = (v(r, i * m + c) - v(r, (i - 1) * m + c)) / dt;
        out[i * m + c] = Number.isNaN(d) ? 0 : d;
      }
    }
    return out;
  };
  const relBs = relativo((i, c) => v(rosto, i * B + v(cols, c)), nb);
  const relAng = relativo((i, c) => v(cabeca, i * A + c), A);
  const derBs = derivada(relBs, nb);
  const derAng = derivada(relAng, A);
  const F = C.n_atributos_rosto;
  const out = new Float64Array(n * F);
  for (let i = 0; i < n; i++) {
    const o = i * F;
    out.set(relBs.subarray(i * nb, (i + 1) * nb), o);
    out.set(derBs.subarray(i * nb, (i + 1) * nb), o + nb);
    out.set(relAng.subarray(i * A, (i + 1) * A), o + 2 * nb);
    out.set(derAng.subarray(i * A, (i + 1) * A), o + 2 * nb + A);
    out[o + 2 * nb + 2 * A] = v(ok, i);
  }
  return out;
}

/** A janela do sinal → (N_QUADROS × 178) float32, igual ao normalizar(..., extra=atributos_rosto(...)). */
export function normalizar(j: Janela): Float32Array {
  const n = j.tempoMs.length;
  if (n === 0 || j.pontos.length !== n * NP * 2) throw new SequenciaVazia("formato inesperado dos pontos");
  if (j.rosto.length !== n * C.n_blendshapes || j.cabeca.length !== n * C.n_angulos) {
    throw new SequenciaVazia("rosto sem um valor por quadro");
  }
  const t = segundos(n, j.tempoMs);
  const extraTodo = atributosRosto(j.rosto, j.cabeca, n, t);
  const limpo = limpar(j.pontos, n, j.largura, j.altura, t);
  const [a, b] = trechoComMaos(limpo, n);
  const m = b - a;
  const sub = limpo.slice(a * NP * 2, b * NP * 2);
  const xy = proporcional(sub, j.largura, j.altura);

  let centroX: number;
  let centroY: number;
  let escala: number;
  const ref = ombros(xy, m);
  if (ref !== null) {
    ({ cx: centroX, cy: centroY, escala } = ref);
  } else {
    let sx = 0;
    let sy = 0;
    let cont = 0;
    for (let i = 0; i < xy.length; i += 2) {
      if (Number.isNaN(v(xy, i))) continue;
      sx += v(xy, i);
      sy += v(xy, i + 1);
      cont++;
    }
    centroX = cont ? sx / cont : (0.5 * j.largura) / j.altura;
    centroY = cont ? sy / cont : 0.5;
    escala = 0.25;
  }

  const pres = presenca(sub, m);
  const F = N_ATRIBUTOS_TOTAL;
  const FR = C.n_atributos_rosto;
  const quadros = new Float64Array(m * F);
  for (let i = 0; i < m; i++) {
    const o = i * F;
    for (let k = 0; k < NP; k++) {
      const x = (v(xy, ix(i, k, 0)) - centroX) / escala;
      const y = (v(xy, ix(i, k, 1)) - centroY) / escala;
      quadros[o + 2 * k] = Number.isNaN(x) ? 0 : x;
      quadros[o + 2 * k + 1] = Number.isNaN(y) ? 0 : y;
    }
    for (let c = 0; c < 3; c++) quadros[o + 2 * NP + c] = v(pres, i * 3 + c);
    for (let c = 0; c < FR; c++) {
      const e = v(extraTodo, (a + i) * FR + c);
      quadros[o + C.n_atributos + c] = Number.isNaN(e) ? 0 : e;
    }
  }
  return Float32Array.from(reamostrar(quadros, m, F, C.n_quadros));
}

/** Matriz de rotação 3 × 3 (por linhas) → (guinada, arfagem, rolagem) em graus; NaN se inválida. */
export function angulos(r: readonly number[]): [number, number, number] {
  const nan: [number, number, number] = [Number.NaN, Number.NaN, Number.NaN];
  if (r.length !== 9 || !r.every(Number.isFinite)) return nan;
  const m = (i: number, k: number) => v(r, i * 3 + k);
  const normas = [0, 1, 2].map((k) => Math.sqrt(m(0, k) ** 2 + m(1, k) ** 2 + m(2, k) ** 2));
  if (normas.some((x) => x < 1e-9)) return nan;
  const q = (i: number, k: number) => m(i, k) / v(normas, k);
  const graus = (x: number) => Math.fround((x * 180) / Math.PI);
  const guinada = Math.asin(Math.min(1, Math.max(-1, -q(2, 0))));
  const arfagem = Math.atan2(q(2, 1), q(2, 2));
  const rolagem = Math.atan2(q(1, 0), q(0, 0));
  return [graus(guinada), graus(arfagem), graus(rolagem)];
}
