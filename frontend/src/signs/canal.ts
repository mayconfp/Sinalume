// Canal do worker com o servidor (WebSocket /signs/ao-vivo, docs/balanceamento.md). Mesma origem: o
// navegador manda os cookies da sessão sozinho, e nada além do quadro sai daqui. Os quadros vão em ordem, e
// as respostas voltam na mesma ordem; cada uma é conferida contra o quadro mais antigo ainda sem resposta
// (`lerResposta`). Resposta fora do formato fecha o canal, e o worker volta ao aparelho.

import { lerResposta, type Extraido } from "./aoVivo";

export interface EventosCanal {
  aberto(): void;
  resposta(extraido: Extraido, tMs: number, idaEVoltaMs: number): void;
  /** O canal fechou sem o worker pedir (o código diz por quê; ver `Fechamento` em aoVivo.ts). */
  fechado(codigo: number): void;
}

/** O pedaço do WebSocket que o canal usa (os testes passam um falso). */
export interface SocketMinimo {
  binaryType: BinaryType;
  send(dados: ArrayBuffer): void;
  close(codigo?: number): void;
  onopen: ((evento: Event) => void) | null;
  onmessage: ((evento: MessageEvent) => void) | null;
  onclose: ((evento: CloseEvent) => void) | null;
  onerror: ((evento: Event) => void) | null;
}

/** Fechamento do lado do worker por resposta fora do protocolo (só para o evento; o socket fecha com 1000). */
export const PROTOCOLO = 4400;

export class Canal {
  estado: "fechado" | "abrindo" | "aberto" = "fechado";
  private socket: SocketMinimo | null = null;
  private pendentes: { tMs: number; enviadoEm: number }[] = [];

  constructor(
    private readonly url: string,
    private readonly eventos: EventosCanal,
    private readonly relogio: () => number = () => performance.now(),
    private readonly criar: (url: string) => SocketMinimo = (u) => new WebSocket(u),
  ) {}

  get emVoo(): number {
    return this.pendentes.length;
  }

  abrir(): void {
    if (this.estado !== "fechado") return;
    this.estado = "abrindo";
    const socket = this.criar(this.url);
    this.socket = socket;
    socket.binaryType = "arraybuffer";
    socket.onopen = () => {
      if (this.socket !== socket) return;
      this.estado = "aberto";
      this.eventos.aberto();
    };
    socket.onmessage = (evento) => {
      if (this.socket === socket) this.mensagem(evento.data);
    };
    socket.onclose = (evento) => {
      if (this.socket !== socket) return;
      this.limpar();
      this.eventos.fechado(evento.code);
    };
    socket.onerror = () => undefined; // o onclose vem em seguida, com o código
  }

  /** Manda um quadro já montado (`montarMensagem`). false se o canal não está aberto. */
  enviar(tMs: number, mensagem: ArrayBuffer): boolean {
    if (this.estado !== "aberto" || this.socket === null) return false;
    this.pendentes.push({ tMs, enviadoEm: this.relogio() });
    this.socket.send(mensagem);
    return true;
  }

  /** Fecha por decisão do worker (sem o evento `fechado`). */
  fechar(): void {
    const socket = this.socket;
    this.limpar();
    socket?.close(1000);
  }

  private mensagem(dados: unknown): void {
    const pendente = this.pendentes[0];
    const extraido = pendente === undefined ? null : lerResposta(dados, pendente.tMs);
    if (pendente === undefined || extraido === null) {
      this.fechar();
      this.eventos.fechado(PROTOCOLO);
      return;
    }
    this.pendentes.shift();
    this.eventos.resposta(extraido, pendente.tMs, this.relogio() - pendente.enviadoEm);
  }

  private limpar(): void {
    this.socket = null;
    this.estado = "fechado";
    this.pendentes = [];
  }
}
