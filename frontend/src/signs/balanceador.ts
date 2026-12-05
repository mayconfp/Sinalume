// Balanceador do reconhecimento entre o aparelho e o servidor (docs/balanceamento.md). Puro: recebe
// medidas com o instante (`agora`, em ms) e decide onde cada etapa roda. O worker mede, pergunta e obedece.
//
// Extração (MediaPipe, a cada quadro):
// - vai para o servidor quando o aparelho fica abaixo de MIN_QPS quadros por segundo numa janela de
//   JANELA_MS (depois do aquecimento), só se a pessoa não desligou o uso do servidor e ele não recusou há
//   pouco;
// - volta para o aparelho quando o servidor fica lento (ida e volta acima de MAX_IDA_E_VOLTA_MS), recusa
//   (cheio, fora do ar, sessão que não renova) ou a pessoa desliga. As primeiras AQUECIMENTO_SERVIDOR respostas
//   de cada conexão não contam: elas esperam o servidor criar os modelos (~0,5 s) e fariam um servidor bom
//   parecer lento (medido no celular: a sessão caía depois de 6 quadros);
// - para voltar sozinha, a cada SONDA_MS o worker extrai um quadro também no aparelho: SONDAS_BOAS sondas
//   seguidas boas trazem de volta. Boa é abaixo de 1000 / VOLTA_QPS ms (folga sobre o MIN_QPS, para não ficar
//   trocando) ou, quando o servidor também entrega pouco, uma sonda que faria o aparelho VANTAGEM_APARELHO
//   vezes mais rápido que o servidor (medido no notebook: ~13 quadros por segundo no aparelho contra 7,6 pelo
//   servidor, e a extração ficava no servidor).
// Classificação (os dois GRU, uma vez por sinal): no servidor quando passa de MAX_CLASSIFICAR_MS no aparelho;
// a cada SONDA_MS um sinal é classificado no aparelho de novo e volta se ficar abaixo de VOLTA_CLASSIFICAR_MS.

export type Lado = "aparelho" | "servidor";
export type Falha = "cheio" | "fora";

export const LIMITES = {
  janelaMs: 2000,
  aquecimentoMs: 1500,
  minQps: 10,
  voltaQps: 15,
  maxIdaEVoltaMs: 400,
  vantagemAparelho: 1.25,
  amostrasIdaEVolta: 6,
  aquecimentoServidor: 5,
  sondaMs: 30_000,
  maxSondaMs: 300_000,
  /** Voltou ao aparelho pela sonda e caiu de novo antes disso: a volta não se sustentou. */
  voltaCurtaMs: 20_000,
  sondasBoas: 2,
  esperaCheioMs: 60_000,
  esperaForaMs: 30_000,
  maxClassificarMs: 150,
  voltaClassificarMs: 100,
};
export type Limites = typeof LIMITES;

function mediana(v: readonly number[]): number {
  const o = [...v].sort((a, b) => a - b);
  const m = Math.floor(o.length / 2);
  return o.length % 2 === 1 ? (o[m] ?? 0) : ((o[m - 1] ?? 0) + (o[m] ?? 0)) / 2;
}

export class Balanceador {
  private alvoExtracao: Lado = "aparelho";
  private permitido = true;
  private possivel = true;
  private inicioMedida: number | null = null;
  private instantes: number[] = [];
  private bloqueadoAte = 0;
  private idas: number[] = [];
  private respostas: number[] = [];
  private aquecendo = 0;
  private ultimaSonda = 0;
  private intervaloSonda: number;
  private voltouPelaSondaEm: number | null = null;
  private sondasSeguidas = 0;
  private classificacao: Lado = "aparelho";
  private custoClassificar: number | null = null;
  private ultimaSondaClassificar = 0;

  constructor(private readonly l: Limites = LIMITES) {
    this.intervaloSonda = l.sondaMs;
  }

  /** Onde a extração deve rodar. O worker abre (ou fecha) o canal com o servidor para chegar lá. */
  get extracao(): Lado {
    return this.alvoExtracao;
  }

  /** Onde o próximo sinal deve ser classificado (sem a sonda; ver `classificarNoAparelho`). */
  get ladoClassificacao(): Lado {
    return this.classificacao;
  }

  /** A pessoa ligou ou desligou "Usar o servidor quando o aparelho estiver lento". */
  permitir(usar: boolean, agora: number): void {
    this.permitido = usar;
    if (!usar && this.alvoExtracao === "servidor") this.voltarAoAparelho(agora);
  }

  /** O navegador não consegue mandar quadros (sem OffscreenCanvas ou JPEG): só o aparelho. */
  semServidor(agora: number): void {
    this.possivel = false;
    if (this.alvoExtracao === "servidor") this.voltarAoAparelho(agora);
  }

  /** Um quadro extraído no aparelho, com a extração no aparelho. */
  quadroNoAparelho(agora: number): void {
    if (this.alvoExtracao !== "aparelho") return;
    this.inicioMedida ??= agora;
    this.instantes.push(agora);
    while (this.instantes.length > 2 && (this.instantes[1] ?? agora) <= agora - this.l.janelaMs) this.instantes.shift();
    if (agora - this.inicioMedida < this.l.aquecimentoMs + this.l.janelaMs) return;
    if (this.quadrosPorSegundo() >= this.l.minQps) return;
    if (this.permitido && this.possivel && agora >= this.bloqueadoAte) {
      // A sonda mede um quadro isolado e pode sair otimista: se a volta não se sustentou, sonda menos vezes
      // (o dobro, até MAX_SONDA_MS), em vez de ficar trocando de lado e perdendo o sinal em andamento.
      const curta = this.voltouPelaSondaEm !== null && agora - this.voltouPelaSondaEm < this.l.voltaCurtaMs;
      this.intervaloSonda = curta ? Math.min(this.intervaloSonda * 2, this.l.maxSondaMs) : this.l.sondaMs;
      this.voltouPelaSondaEm = null;
      this.alvoExtracao = "servidor";
      this.idas = [];
      this.ultimaSonda = agora;
      this.sondasSeguidas = 0;
    }
  }

  /** Quadros por segundo medidos no aparelho na janela (0 sem medida). */
  quadrosPorSegundo(): number {
    const primeiro = this.instantes[0];
    const ultimo = this.instantes.at(-1);
    if (primeiro === undefined || ultimo === undefined || ultimo <= primeiro) return 0;
    return ((this.instantes.length - 1) * 1000) / (ultimo - primeiro);
  }

  /** O canal com o servidor abriu (a primeira vez ou de novo): as primeiras respostas são de aquecimento. */
  canalAberto(): void {
    this.aquecendo = this.l.aquecimentoServidor;
  }

  /** Uma resposta do servidor, com o tempo de ida e volta do quadro. */
  quadroNoServidor(agora: number, idaEVoltaMs: number): void {
    if (this.alvoExtracao !== "servidor") return;
    if (this.aquecendo > 0) {
      this.aquecendo--;
      return;
    }
    this.respostas.push(agora);
    while (this.respostas.length > 2 && (this.respostas[1] ?? agora) <= agora - this.l.janelaMs) this.respostas.shift();
    this.idas.push(idaEVoltaMs);
    if (this.idas.length > this.l.amostrasIdaEVolta) this.idas.shift();
    if (this.idas.length === this.l.amostrasIdaEVolta && mediana(this.idas) > this.l.maxIdaEVoltaMs) {
      this.bloqueadoAte = agora + this.l.esperaCheioMs;
      this.voltarAoAparelho(agora);
    }
  }

  /** Mediana da ida e volta recente (null sem medida). */
  idaEVolta(): number | null {
    return this.idas.length > 0 ? mediana(this.idas) : null;
  }

  /** Hora de extrair um quadro também no aparelho, para ver se ele já aguenta sozinho. */
  deveSondar(agora: number): boolean {
    return this.alvoExtracao === "servidor" && agora - this.ultimaSonda >= this.intervaloSonda;
  }

  /** Resultado da sonda: o custo da extração de um quadro no aparelho, em ms. */
  sondou(agora: number, custoMs: number): void {
    this.ultimaSonda = agora;
    if (this.alvoExtracao !== "servidor") return;
    const servidor = this.quadrosPorSegundoServidor();
    const boa =
      custoMs <= 1000 / this.l.voltaQps ||
      (servidor > 0 && 1000 / custoMs >= this.l.minQps && 1000 / custoMs >= this.l.vantagemAparelho * servidor);
    this.sondasSeguidas = boa ? this.sondasSeguidas + 1 : 0;
    if (this.sondasSeguidas >= this.l.sondasBoas) {
      this.voltarAoAparelho(agora);
      this.voltouPelaSondaEm = agora;
    }
  }

  /** Respostas por segundo do servidor na janela (0 sem medida). */
  quadrosPorSegundoServidor(): number {
    const primeiro = this.respostas[0];
    const ultimo = this.respostas.at(-1);
    if (primeiro === undefined || ultimo === undefined || ultimo <= primeiro) return 0;
    return ((this.respostas.length - 1) * 1000) / (ultimo - primeiro);
  }

  /** O servidor recusou, caiu ou não renovou a sessão: volta ao aparelho e espera antes de tentar de novo. */
  servidorFalhou(agora: number, falha: Falha): void {
    this.bloqueadoAte = agora + (falha === "cheio" ? this.l.esperaCheioMs : this.l.esperaForaMs);
    if (this.alvoExtracao === "servidor") this.voltarAoAparelho(agora);
  }

  private voltarAoAparelho(agora: number): void {
    this.alvoExtracao = "aparelho";
    this.inicioMedida = agora; // mede o aparelho de novo, com aquecimento
    this.instantes = [];
    this.idas = [];
    this.respostas = [];
    this.sondasSeguidas = 0;
  }

  /** Classificar este sinal no aparelho? Sim no modo aparelho e, no modo servidor, a cada SONDA_MS. */
  classificarNoAparelho(agora: number): boolean {
    if (this.classificacao === "aparelho") return true;
    if (agora - this.ultimaSondaClassificar < this.l.sondaMs) return false;
    this.ultimaSondaClassificar = agora;
    return true;
  }

  /** Quanto custou classificar um sinal no aparelho. */
  classificou(agora: number, ms: number): void {
    this.custoClassificar = this.custoClassificar === null ? ms : 0.5 * this.custoClassificar + 0.5 * ms;
    if (this.classificacao === "aparelho" && this.custoClassificar > this.l.maxClassificarMs) {
      this.classificacao = "servidor";
      this.ultimaSondaClassificar = agora;
    } else if (this.classificacao === "servidor" && ms <= this.l.voltaClassificarMs) {
      this.classificacao = "aparelho";
      this.custoClassificar = ms;
    }
  }
}
