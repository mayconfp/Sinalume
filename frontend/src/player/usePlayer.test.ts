import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LIMITE_CARREGAR_MS, usePlayer } from "./usePlayer";

const PLAYER = "http://127.0.0.1:8001";

function montar() {
  const iframe = document.createElement("iframe");
  document.body.append(iframe);
  const ref = { current: iframe };
  const hook = renderHook(() => usePlayer(ref, PLAYER));
  const doPlayer = (data: unknown) => {
    act(() => {
      window.dispatchEvent(new MessageEvent("message", { data, origin: PLAYER, source: iframe.contentWindow }));
    });
  };
  return { hook, iframe, doPlayer };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
});

afterEach(() => {
  vi.useRealTimers();
  document.body.replaceChildren();
});

describe("usePlayer: avatar que não carrega", () => {
  it("depois do limite, desiste: erro 'demorou' e sinalizar devolve false (a tela segue só com texto)", () => {
    const { hook } = montar();
    expect(hook.result.current.erro).toBeNull();
    expect(hook.result.current.sinalizar(["OI"])).toBe(true); // ainda carregando: guarda para depois
    act(() => {
      vi.advanceTimersByTime(LIMITE_CARREGAR_MS);
    });
    expect(hook.result.current.erro).toBe("demorou");
    expect(hook.result.current.sinalizar(["OI"])).toBe(false);
  });

  it("se o avatar fica pronto antes do limite, nada muda", () => {
    const { hook, doPlayer } = montar();
    doPlayer({ tipo: "pronto" });
    act(() => {
      vi.advanceTimersByTime(LIMITE_CARREGAR_MS * 2);
    });
    expect(hook.result.current.pronto).toBe(true);
    expect(hook.result.current.erro).toBeNull();
  });

  it("se o avatar chega depois do limite, volta a ser usado", () => {
    const { hook, iframe, doPlayer } = montar();
    act(() => {
      vi.advanceTimersByTime(LIMITE_CARREGAR_MS);
    });
    expect(hook.result.current.erro).toBe("demorou");
    const postMessage = vi.spyOn(iframe.contentWindow as Window, "postMessage");
    doPlayer({ tipo: "pronto" });
    expect(hook.result.current.erro).toBeNull();
    expect(hook.result.current.sinalizar(["OI"])).toBe(true);
    expect(postMessage).toHaveBeenCalledWith({ tipo: "glosa", texto: "OI" }, PLAYER);
  });
});
