/** `fetch` falso para os testes: responde por caminho e guarda as chamadas. */
import { vi } from "vitest";

export interface Chamada {
  path: string;
  init: RequestInit;
}

/** `bruto`: corpo binário (ex.: WAV), sem o Content-Type de JSON. */
type Resposta = { status: number; body?: unknown; bruto?: ArrayBuffer; headers?: Record<string, string> };
type Rota = Resposta | ((chamada: Chamada) => Resposta | Promise<Resposta>);

export function jsonResponse({ status, body, bruto, headers }: Resposta): Response {
  if (bruto !== undefined) return new Response(bruto, { status, headers: headers ?? {} });
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function fakeFetch(rotas: Record<string, Rota | Rota[]>) {
  const chamadas: Chamada[] = [];
  const filas = new Map(Object.entries(rotas).map(([k, v]) => [k, Array.isArray(v) ? [...v] : v]));
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const path = typeof input === "string" ? input : input instanceof URL ? input.pathname : input.url;
    const chamada = { path, init };
    chamadas.push(chamada);
    const rota = filas.get(path);
    const atual = Array.isArray(rota) ? (rota.length > 1 ? rota.shift() : rota[0]) : rota;
    if (atual === undefined) return jsonResponse({ status: 404, body: { detail: "Recurso não encontrado" } });
    return jsonResponse(typeof atual === "function" ? await atual(chamada) : atual);
  });
  vi.stubGlobal("fetch", fn);
  return { fn, chamadas };
}

export function headerDe(chamada: Chamada | undefined, nome: string): string | null {
  return new Headers(chamada?.init.headers).get(nome);
}

export function definirCookieCsrf(valor: string | null): void {
  Object.defineProperty(document, "cookie", {
    configurable: true,
    get: () => (valor === null ? "" : `outro=1; __Host-sl_csrf=${valor}`),
  });
}
