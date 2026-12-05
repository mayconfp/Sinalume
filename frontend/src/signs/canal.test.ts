// Canal do worker com o servidor (docs/balanceamento.md), com um WebSocket falso.
import { describe, expect, it, vi } from "vitest";

import { TAMANHO_RESPOSTA } from "./aoVivo";
import { Canal, PROTOCOLO, type EventosCanal, type SocketMinimo } from "./canal";

class SocketFalso implements SocketMinimo {
  binaryType: BinaryType = "blob";
  enviados: ArrayBuffer[] = [];
  fechadoCom: number | null = null;
  onopen: SocketMinimo["onopen"] = null;
  onmessage: SocketMinimo["onmessage"] = null;
  onclose: SocketMinimo["onclose"] = null;
  onerror: SocketMinimo["onerror"] = null;
  constructor(readonly url: string) {}
  send(dados: ArrayBuffer) {
    this.enviados.push(dados);
  }
  close(codigo?: number) {
    this.fechadoCom = codigo ?? 1005;
  }
  abrir() {
    this.onopen?.(new Event("open"));
  }
  receber(dados: unknown) {
    this.onmessage?.(new MessageEvent("message", { data: dados }));
  }
  cair(codigo: number) {
    this.onclose?.(new CloseEvent("close", { code: codigo }));
  }
}

function resposta(tMs: number): ArrayBuffer {
  const out = new ArrayBuffer(TAMANHO_RESPOSTA);
  const view = new DataView(out);
  [0x53, 0x50, 0x46, 0x31].forEach((b, i) => {
    view.setUint8(i, b);
  });
  view.setFloat64(4, tMs, true);
  for (let i = 12; i < TAMANHO_RESPOSTA; i += 4) view.setFloat32(i, Number.NaN, true);
  return out;
}

function montar() {
  let agora = 0;
  const sockets: SocketFalso[] = [];
  const eventos = { aberto: vi.fn(), resposta: vi.fn(), fechado: vi.fn() } satisfies EventosCanal;
  const canal = new Canal(
    "wss://app.exemplo/signs/ao-vivo",
    eventos,
    () => agora,
    (url) => {
      const s = new SocketFalso(url);
      sockets.push(s);
      return s;
    },
  );
  return {
    canal,
    eventos,
    socket: () => sockets.at(-1) ?? new SocketFalso(""),
    sockets,
    avancar: (ms: number) => {
      agora += ms;
    },
  };
}

describe("canal com o servidor", () => {
  it("abre em binário, manda quadros e entrega as respostas na ordem, com a ida e volta", () => {
    const { canal, eventos, socket, avancar } = montar();
    canal.abrir();
    expect(socket().binaryType).toBe("arraybuffer");
    expect(socket().url).toBe("wss://app.exemplo/signs/ao-vivo");
    expect(canal.enviar(1, new ArrayBuffer(8))).toBe(false); // ainda abrindo
    socket().abrir();
    expect(eventos.aberto).toHaveBeenCalledOnce();
    expect(canal.enviar(10, new ArrayBuffer(8))).toBe(true);
    avancar(30);
    expect(canal.enviar(20, new ArrayBuffer(8))).toBe(true);
    expect(canal.emVoo).toBe(2);
    avancar(90);
    socket().receber(resposta(10));
    expect(eventos.resposta).toHaveBeenLastCalledWith(expect.anything(), 10, 120);
    socket().receber(resposta(20));
    expect(eventos.resposta).toHaveBeenLastCalledWith(expect.anything(), 20, 90);
    expect(canal.emVoo).toBe(0);
  });

  it("resposta fora de ordem, inesperada ou fora do formato fecha o canal", () => {
    for (const ruim of [resposta(99), "texto", new ArrayBuffer(10), null]) {
      const { canal, eventos, socket } = montar();
      canal.abrir();
      socket().abrir();
      canal.enviar(10, new ArrayBuffer(8));
      socket().receber(ruim);
      expect(eventos.fechado).toHaveBeenCalledWith(PROTOCOLO);
      expect(socket().fechadoCom).toBe(1000);
      expect(canal.estado).toBe("fechado");
      expect(canal.enviar(11, new ArrayBuffer(8))).toBe(false);
    }
    const { canal, eventos, socket } = montar();
    canal.abrir();
    socket().abrir();
    socket().receber(resposta(1)); // nada em voo
    expect(eventos.fechado).toHaveBeenCalledWith(PROTOCOLO);
  });

  it("o servidor fecha: o código chega ao worker e nada fica em voo", () => {
    const { canal, eventos, socket } = montar();
    canal.abrir();
    socket().abrir();
    canal.enviar(1, new ArrayBuffer(8));
    socket().cair(4503);
    expect(eventos.fechado).toHaveBeenCalledWith(4503);
    expect(canal.emVoo).toBe(0);
    expect(canal.estado).toBe("fechado");
  });

  it("fechar pelo worker não gera o evento, e um socket antigo não mexe no canal novo", () => {
    const { canal, eventos, sockets } = montar();
    canal.abrir();
    canal.fechar();
    expect(sockets[0]?.fechadoCom).toBe(1000);
    sockets[0]?.cair(1000);
    sockets[0]?.abrir();
    expect(eventos.fechado).not.toHaveBeenCalled();
    expect(eventos.aberto).not.toHaveBeenCalled();
    canal.abrir();
    sockets[1]?.abrir();
    expect(canal.estado).toBe("aberto");
  });
});
