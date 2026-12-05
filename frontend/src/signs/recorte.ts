// Recorte do sinal ao vivo (docs/machine-learning.md). O treino viu vídeos de um sinal só, com um pouco de
// repouso antes e depois; aqui a janela de cada sinal faz o papel desse vídeo:
// - início: uma mão sai do repouso (a regra do limpar(): pulso alto ou em movimento);
// - fim: as mãos voltam ao repouso (ou saem do quadro) por fim_repouso_s, ou o sinal passa de max_s;
// - a janela leva folga_s de folga antes e depois, e só então é normalizada (normalizar.ts).
// Nada fica guardado: o buffer guarda no máximo alguns segundos e é descartado a cada janela.

import { C } from "./constantes";
import { limpar, presenca, type Janela } from "./normalizar";

export interface Quadro {
  tMs: number;
  pontos: Float64Array; // 49 × 2
  rosto: Float64Array; // 52
  cabeca: Float64Array; // 3
}

export type Evento =
  | { tipo: "janela"; janela: Janela }
  | { tipo: "descartada"; motivo: "curta" | "qualidade" };

const AO_VIVO = C.ao_vivo;
const MIN_QUADROS_ATIVOS = 4;
const MIN_CORPO = 0.7;
const HISTORICO_MS = 1_000; // repouso guardado antes do início, para a folga e a velocidade
// Com menos quadros, a velocidade da mão ainda não existe (NaN) e uma mão parada pareceria ativa.
const MIN_HISTORICO = 3;

export class Segmentador {
  private quadros: Quadro[] = [];
  private inicio: number | null = null;
  private ultimoAtivo = 0;
  private ativos = 0;

  constructor(
    private readonly largura: number,
    private readonly altura: number,
  ) {}

  /** Um quadro novo; devolve a janela quando um sinal termina. Tempos estritamente crescentes. */
  adicionar(q: Quadro): Evento | null {
    const ultimo = this.quadros.at(-1);
    if (ultimo !== undefined && q.tMs <= ultimo.tMs) return null;
    this.quadros.push(q);
    const ativo = this.quadros.length >= MIN_HISTORICO && this.ativoNoFim();
    if (this.inicio === null) {
      if (ativo) {
        this.inicio = q.tMs;
        this.ultimoAtivo = q.tMs;
        this.ativos = 1;
      } else {
        this.podar(q.tMs - HISTORICO_MS);
      }
      return null;
    }
    if (ativo) {
      this.ultimoAtivo = q.tMs;
      this.ativos++;
    }
    const parado = q.tMs - this.ultimoAtivo >= AO_VIVO.fim_repouso_s * 1000;
    const longo = q.tMs - this.inicio >= AO_VIVO.max_s * 1000;
    return parado || longo ? this.fechar() : null;
  }

  /** O sinal em andamento até agora, com a folga antes, para o palpite (docs/machine-learning.md); null
   * fora de um sinal ou com poucos quadros ativos. Não muda o estado. */
  parcial(): Janela | null {
    if (this.inicio === null || this.ativos < MIN_QUADROS_ATIVOS) return null;
    const de = this.inicio - AO_VIVO.folga_s * 1000;
    return juntar(
      this.quadros.filter((q) => q.tMs >= de),
      this.largura,
      this.altura,
    );
  }

  /** Esquece tudo (câmera parada, aba oculta). */
  reiniciar(): void {
    this.quadros = [];
    this.inicio = null;
    this.ativos = 0;
  }

  private fechar(): Evento {
    const inicio = this.inicio ?? 0;
    const de = inicio - AO_VIVO.folga_s * 1000;
    const ate = this.ultimoAtivo + AO_VIVO.folga_s * 1000;
    const janela = this.quadros.filter((q) => q.tMs >= de && q.tMs <= ate);
    const ativos = this.ativos;
    this.reiniciar();
    if (ativos < MIN_QUADROS_ATIVOS) return { tipo: "descartada", motivo: "curta" };
    const comCorpo = janela.filter((q) => !Number.isNaN(q.pontos[2 * C.ombro_esq] ?? Number.NaN)).length;
    if (comCorpo / janela.length < MIN_CORPO) return { tipo: "descartada", motivo: "qualidade" };
    return { tipo: "janela", janela: juntar(janela, this.largura, this.altura) };
  }

  /** Alguma mão presente e fora do repouso no quadro mais novo (a mesma regra da normalização). */
  private ativoNoFim(): boolean {
    const n = this.quadros.length;
    const pontos = juntarPontos(this.quadros);
    const t = Float64Array.from(this.quadros, (q) => q.tMs / 1000);
    const limpos = limpar(pontos, n, this.largura, this.altura, t);
    const pres = presenca(limpos.subarray((n - 1) * C.n_pontos * 2), 1);
    return pres[1] === 1 || pres[2] === 1;
  }

  private podar(desde: number): void {
    const i = this.quadros.findIndex((q) => q.tMs >= desde);
    if (i > 0) this.quadros.splice(0, i);
  }
}

function juntarPontos(quadros: readonly Quadro[]): Float64Array {
  const out = new Float64Array(quadros.length * C.n_pontos * 2);
  quadros.forEach((q, i) => {
    out.set(q.pontos, i * C.n_pontos * 2);
  });
  return out;
}

function juntar(quadros: readonly Quadro[], largura: number, altura: number): Janela {
  const rosto = new Float64Array(quadros.length * C.n_blendshapes);
  const cabeca = new Float64Array(quadros.length * C.n_angulos);
  quadros.forEach((q, i) => {
    rosto.set(q.rosto, i * C.n_blendshapes);
    cabeca.set(q.cabeca, i * C.n_angulos);
  });
  return { largura, altura, tempoMs: quadros.map((q) => q.tMs), pontos: juntarPontos(quadros), rosto, cabeca };
}
