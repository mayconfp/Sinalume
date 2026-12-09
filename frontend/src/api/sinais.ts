import { z } from "../lib/zod";
import { isGlossToken, MAX_TOKEN_CHARS } from "../player/alphabet";
import { MAX_BYTES_PESOS } from "../signs/classificador";
import { C } from "../signs/constantes";
import { TAMANHO_TENSOR } from "../signs/mensagens";
import { N_ATRIBUTOS_TOTAL } from "../signs/normalizar";
import { request, requestBytes } from "./client";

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

/** Começa com "SGW1"; o resto é conferido pelo leitor estrito no worker (signs/classificador.ts). */
export function ehPesos(dados: ArrayBuffer): boolean {
  const b = new Uint8Array(dados, 0, Math.min(4, dados.byteLength));
  return b.length === 4 && b[0] === 0x53 && b[1] === 0x47 && b[2] === 0x57 && b[3] === 0x31;
}

/** Os pesos para classificar no aparelho (docs/machine-learning.md). 404 quando o servidor não libera. */
export function baixarPesos(signal?: AbortSignal): Promise<ArrayBuffer> {
  return requestBytes(
    "/signs/pesos",
    { tipo: "application/octet-stream", maxBytes: MAX_BYTES_PESOS, formatoOk: ehPesos },
    { timeoutMs: 30_000, ...(signal ? { signal } : {}) },
  );
}

// Os pesos baixados ficam na memória da página durante a sessão (docs/machine-learning.md): trocar de tela
// ou religar a câmera não baixa de novo. Nunca em localStorage, IndexedDB ou Cache Storage (a resposta é
// no-store); some ao sair da conta, quando a sessão acaba ou ao recarregar a página.
let pesosDaSessao: Promise<ArrayBuffer> | null = null;

/** Uma cópia dos pesos da sessão (o worker recebe a cópia transferida; o original fica aqui). */
export function pesosDaMemoria(): Promise<ArrayBuffer> {
  const baixando = (pesosDaSessao ??= baixarPesos().catch((erro: unknown) => {
    pesosDaSessao = null; // falhou (404, rede): a próxima câmera tenta de novo
    throw erro;
  }));
  return baixando.then((dados) => dados.slice(0));
}

/** Ao sair da conta ou quando a sessão acaba. */
export function esquecerPesos(): void {
  pesosDaSessao = null;
}

const NomeDoSinal = z.string().min(1).max(64);
/** Nome exato de um sinal do VLibras (o player confere o alfabeto de novo). */
const GlosaDoAvatar = z.array(z.string().min(1).max(MAX_TOKEN_CHARS).refine(isGlossToken)).min(1).max(4);

export const Vocabulario = z.object({
  sinais: z.array(z.object({ nome: NomeDoSinal, avatar: GlosaDoAvatar.nullable() })).max(200),
});

export type Vocabulario = z.infer<typeof Vocabulario>;

/** Os sinais que a câmera reconhece e como o avatar mostra cada um (guia "Sinais que eu reconheço"). */
export function buscarVocabulario(signal?: AbortSignal): Promise<Vocabulario> {
  return request("/signs/vocabulario", Vocabulario, signal ? { signal } : {});
}
