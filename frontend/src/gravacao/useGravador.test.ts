import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { instalarMidia, MediaRecorderFalso } from "../test/midia";
import { MAX_SEGUNDOS, useGravador } from "./useGravador";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function ocultarAba() {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
  document.dispatchEvent(new Event("visibilitychange"));
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
}

describe("gravador", () => {
  it("não pede o microfone ao montar, só quando iniciar() é chamado", async () => {
    const { getUserMedia } = instalarMidia();
    const { result } = renderHook(() => useGravador(vi.fn()));
    expect(getUserMedia).not.toHaveBeenCalled();
    await act(() => result.current.iniciar());
    expect(getUserMedia).toHaveBeenCalledOnce();
    expect(result.current.estado).toBe("gravando");
    expect(MediaRecorderFalso.ultimo?.mimeType).toBe("audio/webm;codecs=opus");
  });

  it("pede mono, com ganho automático, eco e ruído tratados, e grava a 128 kbit/s", async () => {
    const { getUserMedia } = instalarMidia();
    const { result } = renderHook(() => useGravador(vi.fn()));
    await act(() => result.current.iniciar());
    expect(getUserMedia).toHaveBeenCalledWith({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    expect(MediaRecorderFalso.ultimo?.audioBitsPerSecond).toBe(128_000);
  });

  it("ao parar, entrega o áudio e solta o microfone", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    const { track } = instalarMidia();
    const aoTerminar = vi.fn();
    const { result } = renderHook(() => useGravador(aoTerminar));
    await act(() => result.current.iniciar());
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    act(() => {
      result.current.parar();
    });
    expect(aoTerminar).toHaveBeenCalledOnce();
    expect(aoTerminar.mock.calls[0]?.[0]).toBeInstanceOf(Blob);
    expect(track.stop).toHaveBeenCalled();
    expect(result.current.estado).toBe("parado");
  });

  it(`para sozinho em ${String(MAX_SEGUNDOS)} s`, async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    instalarMidia();
    const aoTerminar = vi.fn();
    const { result } = renderHook(() => useGravador(aoTerminar));
    await act(() => result.current.iniciar());
    act(() => {
      vi.advanceTimersByTime(MAX_SEGUNDOS * 1000 + 300);
    });
    expect(aoTerminar).toHaveBeenCalledOnce();
    expect(result.current.estado).toBe("parado");
  });

  it("com a aba oculta, para, descarta o áudio e solta o microfone", async () => {
    const { track } = instalarMidia();
    const aoTerminar = vi.fn();
    const { result } = renderHook(() => useGravador(aoTerminar));
    await act(() => result.current.iniciar());
    act(() => {
      ocultarAba();
    });
    expect(aoTerminar).not.toHaveBeenCalled();
    expect(track.stop).toHaveBeenCalled();
    expect(result.current.erro).toBe("interrompida");
  });

  it("se a track terminar sozinha (permissão revogada), para e avisa", async () => {
    const { track } = instalarMidia();
    const aoTerminar = vi.fn();
    const { result } = renderHook(() => useGravador(aoTerminar));
    await act(() => result.current.iniciar());
    act(() => {
      track.dispatchEvent(new Event("ended"));
    });
    expect(aoTerminar).not.toHaveBeenCalled();
    expect(result.current.erro).toBe("interrompida");
  });

  it("ao sair da tela, solta o microfone sem entregar nada", async () => {
    const { track } = instalarMidia();
    const aoTerminar = vi.fn();
    const { result, unmount } = renderHook(() => useGravador(aoTerminar));
    await act(() => result.current.iniciar());
    unmount();
    expect(track.stop).toHaveBeenCalled();
    expect(aoTerminar).not.toHaveBeenCalled();
  });

  it("microfone negado vira um erro claro", async () => {
    instalarMidia({ negar: true });
    const { result } = renderHook(() => useGravador(vi.fn()));
    await act(() => result.current.iniciar());
    expect(result.current.erro).toBe("microfone_bloqueado");
    expect(result.current.estado).toBe("parado");
  });

  it("gravação curta demais não é enviada", async () => {
    instalarMidia();
    const aoTerminar = vi.fn();
    const { result } = renderHook(() => useGravador(aoTerminar));
    await act(() => result.current.iniciar());
    act(() => {
      result.current.parar();
    });
    expect(aoTerminar).not.toHaveBeenCalled();
    expect(result.current.erro).toBe("curta");
  });
});
