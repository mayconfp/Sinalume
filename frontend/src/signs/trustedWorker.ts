// Criação do worker dos sinais pela política de Trusted Types `signs-worker` (a única liberada no CSP do
// app). A política só aceita a URL exata do worker do build; qualquer outra URL é recusada.
import workerUrl from "./signs-worker.ts?worker&url";

interface PoliticaTT {
  createScriptURL(url: string): unknown;
}
interface FabricaTT {
  createPolicy(nome: string, regras: { createScriptURL: (url: string) => string }): PoliticaTT;
}

export const NOME_POLITICA = "signs-worker";

let politica: PoliticaTT | null = null;

/** A URL aceita pela política: só a do worker do build. */
export function urlPermitida(url: string): string {
  if (url !== workerUrl) throw new TypeError("URL de worker não permitida");
  return url;
}

export function criarWorker(): Worker {
  const fabrica = (globalThis as { trustedTypes?: FabricaTT }).trustedTypes;
  let url: string = workerUrl;
  if (fabrica !== undefined) {
    politica ??= fabrica.createPolicy(NOME_POLITICA, { createScriptURL: urlPermitida });
    // O Worker aceita TrustedScriptURL; a tipagem do DOM ainda pede string.
    url = politica.createScriptURL(workerUrl) as string;
  }
  return new Worker(url, { type: "module", name: "sinais" });
}
