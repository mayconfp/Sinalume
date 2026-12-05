/**
 * O convite da chamada chega no fragmento do link (`/chamada/entrar#convite=<token>`): o fragmento não
 * vai ao servidor nem ao Referer. Ele é lido uma vez, sai do endereço (history.replaceState) e fica só
 * nesta variável do módulo, em memória, enquanto a pessoa entra na conta. Nunca em storage.
 */
import { isTokenConvite } from "../api/chamada";

let pendente: string | null = null;

/** Lê o `#convite=` do endereço atual, limpa o fragmento e guarda o token (se tiver o formato certo). */
export function lerConviteDoEndereco(janela: Window = window): void {
  const hash = janela.location.hash;
  if (!hash.startsWith("#convite=")) return;
  const token = hash.slice("#convite=".length);
  janela.history.replaceState(janela.history.state, "", janela.location.pathname + janela.location.search);
  if (isTokenConvite(token)) pendente = token;
}

/** Devolve o convite guardado e o esquece (uso único). */
export function pegarConvite(): string | null {
  const token = pendente;
  pendente = null;
  return token;
}

export function temConvite(): boolean {
  return pendente !== null;
}
