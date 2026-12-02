import { z } from "../lib/zod";
import { C } from "../signs/constantes";
import { TAMANHO_TENSOR } from "../signs/mensagens";
import { N_ATRIBUTOS_TOTAL } from "../signs/normalizar";
import { request } from "./client";

const MAGICO = [0x53, 0x47, 0x4e, 0x31]; // "SGN1"
const CABECALHO = 12; // <4sHHHH (backend/src/module/signs/service.py)

export const Classificacao = z.object({
  sinal: z.string().max(64).nullable(),
  candidatos: z
    .array(z.object({ sinal: z.string().max(64), probabilidade: z.number().min(0).max(1) }))
    .max(3),
});

export type Classificacao = z.infer<typeof Classificacao>;

/** Cabeçalho fixo e o tensor em float32 little-endian, no formato que a API confere. */
export function corpoDoSinal(tensor: Float32Array): Blob {
  if (tensor.length !== TAMANHO_TENSOR || !tensor.every(Number.isFinite)) throw new RangeError("tensor inválido");
  const buffer = new ArrayBuffer(CABECALHO + tensor.length * 4);
  const view = new DataView(buffer);
  MAGICO.forEach((b, i) => {
    view.setUint8(i, b);
  });
  view.setUint16(4, C.versao_normalizacao, true);
  view.setUint16(6, C.versao_rosto, true);
  view.setUint16(8, C.n_quadros, true);
  view.setUint16(10, N_ATRIBUTOS_TOTAL, true);
  tensor.forEach((v, i) => {
    view.setFloat32(CABECALHO + i * 4, v, true);
  });
  return new Blob([buffer], { type: "application/octet-stream" });
}

/** Um sinal recortado → o sinal reconhecido. Só o tensor normalizado sai do aparelho. */
export function classificarSinal(tensor: Float32Array, signal?: AbortSignal): Promise<Classificacao> {
  return request("/signs/classificar", Classificacao, {
    method: "POST",
    body: corpoDoSinal(tensor),
    ...(signal ? { signal } : {}),
  });
}
