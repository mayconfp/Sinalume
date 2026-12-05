// Mensagens entre a página e o worker dos sinais (docs/machine-learning.md): tipos fechados,
// conferidos dos dois lados antes de usar. Da página saem quadros (ImageBitmap transferido) e os pesos do
// classificador; do worker saem o estado da detecção e, por sinal, o resultado da classificação no
// aparelho (ou o tensor normalizado, quando o classificador não carregou) e o palpite durante o sinal.
// Nenhuma imagem volta do worker.
//
// Balanceamento (docs/balanceamento.md): a página diz se a pessoa permite usar o servidor; o worker diz
// onde cada etapa roda ("modo"), quando aceita o próximo quadro ("livre": com a extração no servidor, até
// 3 quadros ficam em voo) e quando o canal precisa de uma sessão renovada ("renovar").

import type { Lado } from "./balanceador";
import { MAX_BYTES_PESOS } from "./classificador";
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
  /** O arquivo SGW1 baixado pela página (GET /signs/pesos), transferido; o worker confere tudo. */
  | { tipo: "pesos"; dados: ArrayBuffer }
  /** "Usar o servidor quando o aparelho estiver lento" (ligado por padrão, só na memória). */
  | { tipo: "servidor"; usar: boolean }
  /** Resposta ao "renovar": a sessão foi renovada (ok) ou não. */
  | { tipo: "renovado"; ok: boolean }
  | { tipo: "parar" };

export interface CandidatoSinal {
  sinal: string;
  probabilidade: number;
}
const MAX_NOME_SINAL = 64;

/** Onde o MediaPipe roda: GPU (WebGL no worker) ou CPU (WebAssembly), quando a GPU não está disponível. */
export type Delegado = "GPU" | "CPU";

/** Teto de um tempo medido por modelo, em ms (acima disso, a medida está errada). */
const MAX_TEMPO_MS = 60_000;

export type DoWorker =
  | { tipo: "pronto"; delegado: Delegado }
  | { tipo: "erro"; motivo: "modelo" | "carregar" }
  /** O worker aceita o próximo quadro (um "livre" para cada quadro recebido). */
  | { tipo: "livre" }
  /** Onde a extração e a classificação rodam agora, e a ida e volta recente ao servidor (ms). */
  /** idaEVoltaMs: mediana da ida e volta ao servidor; preparoMs: tempo de reduzir e codificar o JPEG no aparelho. */
  | { tipo: "modo"; extracao: Lado; classificacao: Lado; idaEVoltaMs: number | null; preparoMs: number | null }
  /** O servidor recusou a sessão (expirou): a página renova e responde com "renovado". */
  | { tipo: "renovar" }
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
      /** Tempo de cada modelo neste quadro, em ms: mãos, corpo e rosto (NaN quando o rosto não rodou). */
      tempos: Float32Array;
    }
  | { tipo: "sinal"; tensor: Float32Array; quadros: number; duracaoMs: number }
  /** O classificador no aparelho carregou (true) ou os pesos foram recusados (false: segue o servidor). */
  | { tipo: "classificador"; pronto: boolean }
  /** Um sinal recortado e já classificado no aparelho; `ms` é o tempo da classificação. */
  | {
      tipo: "classificado";
      sinal: string | null;
      candidatos: CandidatoSinal[];
      quadros: number;
      duracaoMs: number;
      ms: number;
    }
  /** Palpite durante o sinal (provisório; null quando não há um confiável). Fica só nesta tela. */
  | { tipo: "palpite"; sinal: string | null }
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

function nomeSinal(x: unknown): x is string {
  return typeof x === "string" && x.length > 0 && x.length <= MAX_NOME_SINAL;
}

function candidatos(x: unknown): x is CandidatoSinal[] {
  return (
    Array.isArray(x) &&
    x.length <= 3 &&
    x.every(
      (c: unknown) =>
        objeto(c) &&
        chaves(c, ["sinal", "probabilidade"]) &&
        nomeSinal(c.sinal) &&
        typeof c.probabilidade === "number" &&
        c.probabilidade >= 0 &&
        c.probabilidade <= 1,
    )
  );
}

function janelaValida(quadros: unknown, duracaoMs: unknown): boolean {
  return (
    typeof quadros === "number" &&
    Number.isInteger(quadros) &&
    quadros > 0 &&
    quadros <= 10_000 &&
    typeof duracaoMs === "number" &&
    duracaoMs >= 0 &&
    duracaoMs <= 60_000
  );
}

function lado(x: unknown): x is Lado {
  return x === "aparelho" || x === "servidor";
}

function numeros(v: unknown, n: number, limite: number): v is Float32Array {
  return v instanceof Float32Array && v.length === n && v.every((x) => Number.isNaN(x) || Math.abs(x) <= limite);
}

/** Confere uma mensagem recebida pelo worker. */
export function lerParaWorker(x: unknown): ParaWorker | null {
  if (!objeto(x)) return null;
  if ((x.tipo === "iniciar" || x.tipo === "parar") && chaves(x, ["tipo"])) return { tipo: x.tipo };
  if (x.tipo === "servidor" && chaves(x, ["tipo", "usar"]) && typeof x.usar === "boolean") return { tipo: "servidor", usar: x.usar };
  if (x.tipo === "renovado" && chaves(x, ["tipo", "ok"]) && typeof x.ok === "boolean") return { tipo: "renovado", ok: x.ok };
  if (x.tipo === "quadro" && chaves(x, ["tipo", "imagem", "tMs"])) {
    const { imagem, tMs } = x;
    if (typeof ImageBitmap === "undefined" || !(imagem instanceof ImageBitmap)) return null;
    if (typeof tMs !== "number" || !Number.isFinite(tMs) || tMs < 0) return null;
    if (imagem.width < 1 || imagem.height < 1 || imagem.width > MAX_LADO || imagem.height > MAX_LADO) return null;
    return { tipo: "quadro", imagem, tMs };
  }
  if (x.tipo === "pesos" && chaves(x, ["tipo", "dados"])) {
    const { dados } = x;
    if (!(dados instanceof ArrayBuffer) || dados.byteLength === 0 || dados.byteLength > MAX_BYTES_PESOS) return null;
    return { tipo: "pesos", dados };
  }
  return null;
}

/** Confere uma mensagem recebida pela página. */
export function lerDoWorker(x: unknown): DoWorker | null {
  if (!objeto(x)) return null;
  switch (x.tipo) {
    case "pronto":
      return chaves(x, ["tipo", "delegado"]) && (x.delegado === "GPU" || x.delegado === "CPU")
        ? { tipo: "pronto", delegado: x.delegado }
        : null;
    case "erro":
      return chaves(x, ["tipo", "motivo"]) && (x.motivo === "modelo" || x.motivo === "carregar")
        ? { tipo: "erro", motivo: x.motivo }
        : null;
    case "livre":
    case "renovar":
      return chaves(x, ["tipo"]) ? { tipo: x.tipo } : null;
    case "modo": {
      const { extracao, classificacao, idaEVoltaMs, preparoMs } = x;
      const ms = (v: unknown) => v === null || (typeof v === "number" && v >= 0 && v <= MAX_TEMPO_MS);
      return chaves(x, ["tipo", "extracao", "classificacao", "idaEVoltaMs", "preparoMs"]) &&
        lado(extracao) &&
        lado(classificacao) &&
        ms(idaEVoltaMs) &&
        ms(preparoMs)
        ? { tipo: "modo", extracao, classificacao, idaEVoltaMs: idaEVoltaMs as number | null, preparoMs: preparoMs as number | null }
        : null;
    }
    case "processado": {
      const { maos, corpo, bracos, rosto, pontos, cabeca, recorte, tempos } = x;
      return chaves(x, ["tipo", "maos", "corpo", "bracos", "rosto", "pontos", "cabeca", "recorte", "tempos"]) &&
        typeof maos === "boolean" &&
        typeof corpo === "boolean" &&
        typeof bracos === "boolean" &&
        typeof rosto === "boolean" &&
        pontosValidos(pontos) &&
        numeros(cabeca, 3, 180) &&
        numeros(recorte, 4, 5) &&
        numeros(tempos, 3, MAX_TEMPO_MS) &&
        tempos.every((t) => Number.isNaN(t) || t >= 0)
        ? { tipo: "processado", maos, corpo, bracos, rosto, pontos, cabeca, recorte, tempos }
        : null;
    }
    case "sinal": {
      const { tensor, quadros, duracaoMs } = x;
      return chaves(x, ["tipo", "tensor", "quadros", "duracaoMs"]) &&
        tensor instanceof Float32Array &&
        tensor.length === TAMANHO_TENSOR &&
        tensor.every(Number.isFinite) &&
        janelaValida(quadros, duracaoMs) &&
        typeof quadros === "number" &&
        typeof duracaoMs === "number"
        ? { tipo: "sinal", tensor, quadros, duracaoMs }
        : null;
    }
    case "classificador":
      return chaves(x, ["tipo", "pronto"]) && typeof x.pronto === "boolean" ? { tipo: "classificador", pronto: x.pronto } : null;
    case "classificado": {
      const { sinal, candidatos: lista, quadros, duracaoMs, ms } = x;
      return chaves(x, ["tipo", "sinal", "candidatos", "quadros", "duracaoMs", "ms"]) &&
        (sinal === null || nomeSinal(sinal)) &&
        candidatos(lista) &&
        janelaValida(quadros, duracaoMs) &&
        typeof quadros === "number" &&
        typeof duracaoMs === "number" &&
        typeof ms === "number" &&
        ms >= 0 &&
        ms <= MAX_TEMPO_MS
        ? { tipo: "classificado", sinal, candidatos: lista, quadros, duracaoMs, ms }
        : null;
    }
    case "palpite":
      return chaves(x, ["tipo", "sinal"]) && (x.sinal === null || nomeSinal(x.sinal))
        ? { tipo: "palpite", sinal: x.sinal }
        : null;
    case "descartado":
      return chaves(x, ["tipo", "motivo"]) && (x.motivo === "curta" || x.motivo === "qualidade")
        ? { tipo: "descartado", motivo: x.motivo }
        : null;
    default:
      return null;
  }
}
