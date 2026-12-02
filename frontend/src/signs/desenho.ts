// Desenho dos pontos de mãos e corpo sobre o vídeo da câmera (só no desenvolvimento e nos testes com
// pessoas; sai antes de produção, ver docs/machine-learning.md). Do rosto, nada é desenhado: a regra proíbe a malha.
// Os pontos ficam só na memória da página, no quadro atual.

import { C } from "./constantes";

/** Ligações da mão do MediaPipe (21 pontos). */
const LIGACOES_MAO: readonly (readonly [number, number])[] = [
  [0, 1], [1, 2], [2, 3], [3, 4],
  [0, 5], [5, 6], [6, 7], [7, 8],
  [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16],
  [13, 17], [0, 17], [17, 18], [18, 19], [19, 20],
]; // prettier-ignore

/** Ligações do corpo entre os 7 pontos de pose do extrator (nariz, ombros, cotovelos e pulsos). */
const LIGACOES_CORPO: readonly (readonly [number, number])[] = [
  [C.ombro_esq, C.ombro_dir],
  [C.ombro_esq, 3],
  [3, C.pulso_esq],
  [C.ombro_dir, 4],
  [4, C.pulso_dir],
];

export const CORES = { corpo: "#f5b700", maoEsquerda: "#18b4a8", maoDireita: "#e2557a", cabeca: "#ffffff" } as const;

/** O pedaço do contexto 2D usado aqui (facilita o teste). */
export interface Pincel {
  clearRect(x: number, y: number, w: number, h: number): void;
  beginPath(): void;
  moveTo(x: number, y: number): void;
  lineTo(x: number, y: number): void;
  arc(x: number, y: number, r: number, inicio: number, fim: number): void;
  stroke(): void;
  fill(): void;
  strokeRect(x: number, y: number, w: number, h: number): void;
  setLineDash(segmentos: number[]): void;
  strokeStyle: string | CanvasGradient | CanvasPattern;
  fillStyle: string | CanvasGradient | CanvasPattern;
  lineWidth: number;
}

function ponto(pontos: Float32Array, k: number, w: number, h: number): [number, number] | null {
  const x = pontos[2 * k] ?? Number.NaN;
  const y = pontos[2 * k + 1] ?? Number.NaN;
  return Number.isNaN(x) || Number.isNaN(y) ? null : [x * w, y * h];
}

function desenharParte(
  p: Pincel,
  pontos: Float32Array,
  w: number,
  h: number,
  inicio: number,
  n: number,
  ligacoes: readonly (readonly [number, number])[],
  cor: string,
): void {
  p.strokeStyle = cor;
  p.fillStyle = cor;
  for (const [a, b] of ligacoes) {
    const pa = ponto(pontos, inicio + a, w, h);
    const pb = ponto(pontos, inicio + b, w, h);
    if (pa === null || pb === null) continue;
    p.beginPath();
    p.moveTo(pa[0], pa[1]);
    p.lineTo(pb[0], pb[1]);
    p.stroke();
  }
  for (let k = 0; k < n; k++) {
    const pk = ponto(pontos, inicio + k, w, h);
    if (pk === null) continue;
    p.beginPath();
    p.arc(pk[0], pk[1], 3, 0, 2 * Math.PI);
    p.fill();
  }
}

/** Limpa e desenha mãos e corpo de um quadro (coordenadas de 0 a 1 da imagem) e, se houver, o quadrado
 * da cabeça analisada pelo modelo do rosto (x0, y0, lado na largura, lado na altura, de 0 a 1). */
export function desenharPontos(p: Pincel, pontos: Float32Array, w: number, h: number, recorte?: Float32Array): void {
  p.clearRect(0, 0, w, h);
  p.lineWidth = 2;
  const nMao = C.mao_esq[1] - C.mao_esq[0];
  desenharParte(p, pontos, w, h, C.pose[0], C.pose[1] - C.pose[0], LIGACOES_CORPO, CORES.corpo);
  desenharParte(p, pontos, w, h, C.mao_esq[0], nMao, LIGACOES_MAO, CORES.maoEsquerda);
  desenharParte(p, pontos, w, h, C.mao_dir[0], nMao, LIGACOES_MAO, CORES.maoDireita);
  const [x0 = Number.NaN, y0 = Number.NaN, lw = Number.NaN, lh = Number.NaN] = recorte ?? [];
  if (![x0, y0, lw, lh].some(Number.isNaN)) {
    p.strokeStyle = CORES.cabeca;
    p.setLineDash([6, 4]);
    p.strokeRect(x0 * w, y0 * h, lw * w, lh * h);
    p.setLineDash([]);
  }
}
