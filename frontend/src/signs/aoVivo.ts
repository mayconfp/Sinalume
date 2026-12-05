// Protocolo do WebSocket /signs/ao-vivo (docs/balanceamento.md; backend/src/module/signs/ao_vivo.py).
// Só mensagens binárias. O worker manda o quadro reduzido em JPEG com o tempo dele; o servidor devolve só
// os números do quadro (x e y dos 49 pontos, 52 blendshapes, 3 ângulos e o tempo de cada modelo). A
// resposta é conferida inteira antes de usar: tamanho exato, mágico, o tempo do quadro esperado e cada
// valor dentro da faixa (ou NaN).

import { C } from "./constantes";

const MAGICO_QUADRO = [0x53, 0x51, 0x46, 0x31]; // "SQF1"
const MAGICO_RESPOSTA = [0x53, 0x50, 0x46, 0x31]; // "SPF1"
export const CABECALHO = 12; // <4sd
export const MAX_BYTES_QUADRO = 64 * 1024;
export const MAX_LADO = 640;
export const MAX_PIXELS = 640 * 480;
const MIN_LADO = 16;
const N_PONTOS = C.n_pontos * 2;
const N_VALORES = N_PONTOS + C.n_blendshapes + 3 + 3;
export const TAMANHO_RESPOSTA = CABECALHO + N_VALORES * 4;
const MAX_TEMPO_MS = 60_000;

/** Códigos de fechamento do servidor (4000 a 4999 são da aplicação). */
export const Fechamento = {
  NORMAL: 1000,
  GRANDE: 1009,
  INTERNO: 1011,
  INVALIDO: 4400,
  SEM_SESSAO: 4401,
  OCIOSO: 4408,
  JA_CONECTADO: 4409,
  EXPIROU: 4410,
  LIMITE: 4429,
  INDISPONIVEL: 4503,
} as const;

/** Tamanho do quadro que vai ao servidor: no máximo MAX_LADO de lado e MAX_PIXELS, com lados pares. */
export function tamanhoParaServidor(largura: number, altura: number): { w: number; h: number } {
  const escala = Math.min(1, MAX_LADO / Math.max(largura, altura), Math.sqrt(MAX_PIXELS / (largura * altura)));
  const par = (x: number) => Math.max(MIN_LADO, Math.floor((x * escala) / 2) * 2);
  return { w: par(largura), h: par(altura) };
}

/** Cabeçalho e o JPEG numa mensagem; null se passar do teto (o worker tenta com qualidade menor). */
export function montarMensagem(tMs: number, jpeg: ArrayBuffer): ArrayBuffer | null {
  if (!Number.isFinite(tMs) || tMs < 0) throw new RangeError("tempo inválido");
  if (CABECALHO + jpeg.byteLength > MAX_BYTES_QUADRO) return null;
  const out = new Uint8Array(CABECALHO + jpeg.byteLength);
  out.set(MAGICO_QUADRO, 0);
  new DataView(out.buffer).setFloat64(4, tMs, true);
  out.set(new Uint8Array(jpeg), CABECALHO);
  return out.buffer;
}

/** O que o servidor tirou de um quadro, no mesmo formato da extração no aparelho. */
export interface Extraido {
  pontos: Float64Array;
  rosto: Float64Array;
  angulos: [number, number, number];
  /** Tempo de cada modelo no servidor, em ms: mãos, corpo e rosto (NaN quando o rosto não rodou). */
  tempos: Float32Array;
}

function faixa(v: number, min: number, max: number): boolean {
  return Number.isNaN(v) || (v >= min && v <= max);
}

/** Confere a resposta do quadro `tMs`. Qualquer diferença do esperado: null (o worker fecha o canal). */
export function lerResposta(dados: unknown, tMs: number): Extraido | null {
  if (!(dados instanceof ArrayBuffer) || dados.byteLength !== TAMANHO_RESPOSTA) return null;
  const view = new DataView(dados);
  if (!MAGICO_RESPOSTA.every((b, i) => view.getUint8(i) === b)) return null;
  if (view.getFloat64(4, true) !== tMs) return null;
  const v = new Float32Array(N_VALORES);
  for (let i = 0; i < N_VALORES; i++) v[i] = view.getFloat32(CABECALHO + 4 * i, true);
  const pontos = Float64Array.from(v.subarray(0, N_PONTOS));
  const rosto = Float64Array.from(v.subarray(N_PONTOS, N_PONTOS + C.n_blendshapes));
  const fimRosto = N_PONTOS + C.n_blendshapes;
  const angulos: [number, number, number] = [v[fimRosto] ?? Number.NaN, v[fimRosto + 1] ?? Number.NaN, v[fimRosto + 2] ?? Number.NaN];
  const tempos = Float32Array.from(v.subarray(fimRosto + 3));
  if (!pontos.every((x) => faixa(x, -2, 3))) return null;
  if (!rosto.every((x) => faixa(x, -0.01, 1.01))) return null;
  if (!angulos.every((x) => faixa(x, -180, 180))) return null;
  if (!tempos.every((x) => faixa(x, 0, MAX_TEMPO_MS))) return null;
  return { pontos, rosto, angulos, tempos };
}
