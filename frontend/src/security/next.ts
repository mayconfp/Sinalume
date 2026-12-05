/**
 * Destino depois do login: só caminhos internos, com as mesmas regras do `safe_next` do backend
 * (backend/src/module/auth/security.py) e, além disso, só rotas conhecidas do app.
 */
import { ROTAS } from "../routes";

const DESTINOS = new Set<string>([ROTAS.falar, ROTAS.termos, ROTAS.creditos, ROTAS.chamada, ROTAS.entrarNaChamada]);
const PADRAO = ROTAS.falar;

export function safeNext(value: string | null | undefined): string {
  if (!value || value.length > 512) return PADRAO;
  if (!value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\") || value.includes("\\")) return PADRAO;
  for (const char of value) {
    const code = char.charCodeAt(0);
    if (code < 0x20 || code === 0x7f) return PADRAO;
  }
  let url: URL;
  try {
    url = new URL(value, "http://interno.invalid");
  } catch {
    return PADRAO;
  }
  if (url.origin !== "http://interno.invalid") return PADRAO;
  // Só o caminho: query e fragmento não seguem para o destino.
  return DESTINOS.has(url.pathname) ? url.pathname : PADRAO;
}
