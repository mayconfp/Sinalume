import { describe, expect, it, vi } from "vitest";

import { enviarGlosa, lerMensagemDoPlayer } from "./bridge";

const PLAYER = "http://127.0.0.1:8001";

function evento(data: unknown, origin = PLAYER, source: unknown = "janela-do-player"): MessageEvent<unknown> {
  return { data, origin, source } as unknown as MessageEvent<unknown>;
}

const janela = "janela-do-player" as unknown as Window;

describe("mensagens do player", () => {
  it.each([
    [{ tipo: "pronto" }],
    [{ tipo: "estado", tocando: false }],
    [{ tipo: "progresso", atual: 2, total: 5 }],
    [{ tipo: "erro", codigo: "webgl" }],
  ])("aceita %o vinda do player", (data) => {
    expect(lerMensagemDoPlayer(evento(data), PLAYER, janela)).toEqual(data);
  });

  it("ignora mensagem de outra origem", () => {
    expect(lerMensagemDoPlayer(evento({ tipo: "pronto" }, "http://localhost:5173"), PLAYER, janela)).toBeNull();
    expect(lerMensagemDoPlayer(evento({ tipo: "pronto" }, "https://evil.example"), PLAYER, janela)).toBeNull();
  });

  it("ignora mensagem da origem certa mas de outra janela", () => {
    expect(lerMensagemDoPlayer(evento({ tipo: "pronto" }, PLAYER, "outra-janela"), PLAYER, janela)).toBeNull();
    expect(lerMensagemDoPlayer(evento({ tipo: "pronto" }), PLAYER, null)).toBeNull();
  });

  it.each([
    [{ tipo: "pronto", extra: "<script>" }],
    [{ tipo: "estado", tocando: "sim" }],
    [{ tipo: "progresso", atual: -1, total: 5 }],
    [{ tipo: "progresso", atual: 1.5, total: 5 }],
    [{ tipo: "glosa", texto: "EU" }],
    [{ tipo: "erro", codigo: "x".repeat(100) }],
    ["pronto"],
    [null],
    [{ tipo: "__proto__" }],
  ])("ignora mensagem fora do formato: %o", (data) => {
    expect(lerMensagemDoPlayer(evento(data), PLAYER, janela)).toBeNull();
  });
});

describe("enviar glosa", () => {
  it("manda só para a origem exata do player", () => {
    const postMessage = vi.fn();
    expect(enviarGlosa({ postMessage } as unknown as Window, PLAYER, ["PASSADO", "EU", "IR", "[PONTO]"])).toBe(true);
    expect(postMessage).toHaveBeenCalledWith({ tipo: "glosa", texto: "PASSADO EU IR [PONTO]" }, PLAYER);
  });

  it.each([[[]], [["eu"]], [["<script>"]], [["EU VOU"]], [["😀"]]])("não manda glosa inválida: %o", (tokens) => {
    const postMessage = vi.fn();
    expect(enviarGlosa({ postMessage } as unknown as Window, PLAYER, tokens)).toBe(false);
    expect(postMessage).not.toHaveBeenCalled();
  });
});
