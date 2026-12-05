// Classificador de sinais no aparelho (docs/machine-learning.md). Os dois GRU e a fusão, portados linha a
// linha do backend/src/module/signs/gru.py (padronização pela média e pelo desvio do treino, portas na
// ordem do PyTorch: reset, update, nova; o último estado e a média no tempo da última camada; a saída, o
// softmax e a fusão pela log-probabilidade), e o leitor estrito do arquivo SGW1
// (backend/src/module/signs/pesos_web.py).
//
// O leitor confere tudo antes de usar: mágico, versão, versões da normalização e do rosto, quadros,
// cabeçalho JSON pelo Zod, dimensões com teto, tamanho exato e todos os valores finitos. Sem eval, sem
// biblioteca e sem guardar nada fora da memória do worker.

import { z } from "../lib/zod";

export class ErroPesos extends Error {
  constructor(motivo: string) {
    super(`Pesos recusados: ${motivo}`);
  }
}

/** O que o arquivo precisa ter para casar com a normalização deste build. */
export interface Formato {
  versaoNormalizacao: number;
  versaoRosto: number;
  nQuadros: number;
  nAtributosMaos: number;
  nAtributos: number;
}

export interface Candidato {
  sinal: string;
  probabilidade: number;
}

export interface Resultado {
  /** O sinal reconhecido, ou null ("nenhum sinal", inclusive abaixo do limite). */
  sinal: string | null;
  /** Os 3 mais prováveis, sem o "nenhum sinal". */
  candidatos: Candidato[];
}

const MAGICO = [0x53, 0x47, 0x57, 0x31]; // "SGW1"
const VERSAO = 1;
const CABECALHO = 16; // <4sHHHHI
const MAX_JSON = 64 * 1024;
export const MAX_BYTES_PESOS = 16 * 1024 * 1024;
const MAX_VALOR = 1e4; // nenhum peso treinado passa disso; acima, o arquivo está errado
const EPS = 1e-9;

const Arquitetura = z.strictObject({
  oculto: z.number().int().min(1).max(512),
  camadas: z.number().int().min(1).max(4),
  n_atributos: z.number().int().min(1).max(1024),
});

const Meta = z.strictObject({
  classes: z.array(z.string().min(1).max(64)).min(2).max(256),
  nenhum: z.string().min(1).max(64),
  peso_rosto: z.number().min(0).max(1),
  limite: z.number().min(0).lt(1),
  maos: Arquitetura,
  rosto: Arquitetura,
  atribuicao: z.string().max(4000),
});
type Arquitetura = z.infer<typeof Arquitetura>;

function em(a: ArrayLike<number>, i: number): number {
  return a[i] ?? Number.NaN;
}

function sigmoide(x: number): number {
  return 0.5 * (1 + Math.tanh(0.5 * x)); // sem overflow para |x| grande, como no gru.py
}

/** out = W·v + b, com W (linhas × n) em ordem de linhas e v a partir de `inicio`. */
function matvec(w: Float32Array, v: Float64Array, inicio: number, n: number, b: Float32Array, out: Float64Array): void {
  for (let r = 0; r < out.length; r++) {
    let soma = em(b, r);
    const base = r * n;
    for (let j = 0; j < n; j++) soma += em(w, base + j) * em(v, inicio + j);
    out[r] = soma;
  }
}

interface Camada {
  entrada: number;
  wih: Float32Array;
  whh: Float32Array;
  bih: Float32Array;
  bhh: Float32Array;
}

class GRU {
  constructor(
    private readonly media: Float32Array,
    private readonly desvio: Float32Array,
    private readonly camadas: readonly Camada[],
    private readonly oculto: number,
    private readonly saidaW: Float32Array,
    private readonly saidaB: Float32Array,
  ) {}

  /** Probabilidades de uma janela (t × colunas, em ordem de linhas), usando as primeiras colunas. */
  proba(x: Float32Array, t: number, colunas: number): Float64Array {
    const f = this.media.length;
    const h = this.oculto;
    let seq = new Float64Array(t * f);
    for (let i = 0; i < t; i++) {
      for (let j = 0; j < f; j++) seq[i * f + j] = (em(x, i * colunas + j) - em(this.media, j)) / em(this.desvio, j);
    }
    let largura = f;
    const gi = new Float64Array(3 * h);
    const gh = new Float64Array(3 * h);
    for (const c of this.camadas) {
      const saida = new Float64Array(t * h);
      const estado = new Float64Array(h);
      for (let i = 0; i < t; i++) {
        matvec(c.wih, seq, i * largura, largura, c.bih, gi);
        matvec(c.whh, estado, 0, h, c.bhh, gh);
        for (let k = 0; k < h; k++) {
          const r = sigmoide(em(gi, k) + em(gh, k));
          const zz = sigmoide(em(gi, h + k) + em(gh, h + k));
          const n = Math.tanh(em(gi, 2 * h + k) + r * em(gh, 2 * h + k));
          estado[k] = (1 - zz) * n + zz * em(estado, k);
        }
        saida.set(estado, i * h);
      }
      seq = saida;
      largura = h;
    }
    const rep = new Float64Array(2 * h);
    for (let k = 0; k < h; k++) {
      rep[k] = em(seq, (t - 1) * h + k);
      let soma = 0;
      for (let i = 0; i < t; i++) soma += em(seq, i * h + k);
      rep[h + k] = soma / t;
    }
    const logits = new Float64Array(this.saidaB.length);
    matvec(this.saidaW, rep, 0, 2 * h, this.saidaB, logits);
    return softmax(logits);
  }
}

function softmax(z: Float64Array): Float64Array {
  const maior = Math.max(...z);
  const e = z.map((v) => Math.exp(v - maior));
  const soma = e.reduce((a, b) => a + b, 0);
  return e.map((v) => v / soma);
}

export class Classificador {
  constructor(
    private readonly maos: GRU,
    private readonly rosto: GRU,
    readonly classes: readonly string[],
    private readonly nenhum: string,
    private readonly pesoRosto: number,
    private readonly limite: number,
    private readonly formato: Formato,
  ) {}

  /** Tensor normalizado (nQuadros × nAtributos) → probabilidades da fusão. */
  proba(tensor: Float32Array): Float64Array {
    const { nQuadros, nAtributos } = this.formato;
    if (tensor.length !== nQuadros * nAtributos) throw new RangeError("tensor com formato inesperado");
    const pm = this.maos.proba(tensor, nQuadros, nAtributos);
    const pr = this.rosto.proba(tensor, nQuadros, nAtributos);
    const w = this.pesoRosto;
    return softmax(pm.map((v, i) => (1 - w) * Math.log(v + EPS) + w * Math.log(em(pr, i) + EPS)));
  }

  /** Igual ao Classificador.prever do backend: o limite de confiança vira "nenhum sinal". */
  prever(tensor: Float32Array, k = 3): Resultado {
    const p = this.proba(tensor);
    const iNenhum = this.classes.indexOf(this.nenhum);
    let melhor = 0;
    p.forEach((v, i) => {
      if (v > em(p, melhor)) melhor = i;
    });
    const sinal = melhor === iNenhum || em(p, melhor) < this.limite ? null : (this.classes[melhor] ?? null);
    const ordem = [...p.keys()].filter((i) => i !== iNenhum).sort((a, b) => em(p, b) - em(p, a) || a - b);
    return {
      sinal,
      candidatos: ordem.slice(0, k).map((i) => ({ sinal: this.classes[i] ?? "", probabilidade: em(p, i) })),
    };
  }
}

/** Lê o arquivo SGW1. Qualquer diferença do esperado é ErroPesos. */
export function lerPesos(dados: ArrayBuffer, formato: Formato): Classificador {
  if (dados.byteLength < CABECALHO || dados.byteLength > MAX_BYTES_PESOS) throw new ErroPesos("tamanho");
  const view = new DataView(dados);
  if (!MAGICO.every((b, i) => view.getUint8(i) === b)) throw new ErroPesos("formato");
  const versoes = [4, 6, 8, 10].map((o) => view.getUint16(o, true));
  const esperado = [VERSAO, formato.versaoNormalizacao, formato.versaoRosto, formato.nQuadros];
  if (!versoes.every((v, i) => v === esperado[i])) throw new ErroPesos("versão");
  const nJson = view.getUint32(12, true);
  if (nJson > MAX_JSON || CABECALHO + nJson > dados.byteLength) throw new ErroPesos("cabeçalho");
  let meta: z.infer<typeof Meta>;
  try {
    meta = Meta.parse(JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(new Uint8Array(dados, CABECALHO, nJson))));
  } catch {
    throw new ErroPesos("cabeçalho");
  }
  const nClasses = meta.classes.length;
  if (new Set(meta.classes).size !== nClasses || !meta.classes.includes(meta.nenhum)) throw new ErroPesos("classes");
  if (meta.maos.n_atributos !== formato.nAtributosMaos || meta.rosto.n_atributos !== formato.nAtributos) {
    throw new ErroPesos("atributos");
  }
  const inicio = CABECALHO + nJson + ((4 - ((CABECALHO + nJson) % 4)) % 4);
  const tamanhos = [...tamanhosDe(meta.maos, nClasses), ...tamanhosDe(meta.rosto, nClasses)];
  const total = tamanhos.reduce((a, b) => a + b, 0);
  if (dados.byteLength !== inicio + 4 * total) throw new ErroPesos("tamanho");
  for (let o = CABECALHO + nJson; o < inicio; o++) if (view.getUint8(o) !== 0) throw new ErroPesos("formato");

  let pos = inicio;
  const proximo = (n: number): Float32Array => {
    const a = new Float32Array(n);
    for (let i = 0; i < n; i++, pos += 4) {
      const v = view.getFloat32(pos, true);
      if (!Number.isFinite(v) || Math.abs(v) > MAX_VALOR) throw new ErroPesos("valores");
      a[i] = v;
    }
    return a;
  };
  const gru = (arq: Arquitetura): GRU => {
    const h = arq.oculto;
    const media = proximo(arq.n_atributos);
    const desvio = proximo(arq.n_atributos);
    if (!desvio.every((v) => v > 0)) throw new ErroPesos("valores");
    const camadas: Camada[] = [];
    for (let i = 0; i < arq.camadas; i++) {
      const entrada = i === 0 ? arq.n_atributos : h;
      camadas.push({ entrada, wih: proximo(3 * h * entrada), whh: proximo(3 * h * h), bih: proximo(3 * h), bhh: proximo(3 * h) });
    }
    return new GRU(media, desvio, camadas, h, proximo(nClasses * 2 * h), proximo(nClasses));
  };
  const maos = gru(meta.maos);
  const rosto = gru(meta.rosto);
  return new Classificador(maos, rosto, meta.classes, meta.nenhum, meta.peso_rosto, meta.limite, formato);
}

function tamanhosDe(arq: Arquitetura, nClasses: number): number[] {
  const h = arq.oculto;
  const camadas = Array.from({ length: arq.camadas }, (_, i) => {
    const entrada = i === 0 ? arq.n_atributos : h;
    return 3 * h * entrada + 3 * h * h + 6 * h;
  });
  return [2 * arq.n_atributos, ...camadas, nClasses * 2 * h + nClasses];
}
