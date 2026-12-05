/**
 * Videochamada com convite (docs/architecture.md). O token do LiveKit fica só em memória, nunca
 * em storage; o convite chega no fragmento (#convite=...) e sai do endereço assim que é lido.
 */
import { z } from "../lib/zod";
import { request } from "./client";

/** O mesmo formato do backend (rooms/schemas.py): secrets.token_urlsafe(32). */
const TOKEN_CONVITE = /^[A-Za-z0-9_-]{43}$/;

export const Chamada = z.object({
  id: z.uuid(),
  role: z.enum(["host", "guest"]),
  expires_at: z.string().max(64),
  ended: z.boolean(),
  has_guest: z.boolean(),
  other_present: z.boolean(),
});
export type Chamada = z.infer<typeof Chamada>;

export const Convite = z.object({
  url: z.url({ protocol: /^https?$/ }).max(512),
  expires_at: z.string().max(64),
  // O mesmo link em QR, como no MFA (api/auth.ts): versão 1 (21) a 40 (177).
  qr: z.array(z.string().regex(/^[01]{21,177}$/)).min(21).max(177),
});
export type Convite = z.infer<typeof Convite>;

const Aceite = z.object({ call_id: z.uuid() });

export const TokenSala = z.object({
  url: z.url({ protocol: /^wss?$/ }).max(200),
  token: z.string().min(20).max(4096),
});
export type TokenSala = z.infer<typeof TokenSala>;

export function isTokenConvite(valor: string): boolean {
  return TOKEN_CONVITE.test(valor);
}

/** O id da chamada vai na rota (`/chamada?c=<uuid>`): só um UUID é aceito, nada mais vai para o caminho. */
export function isIdChamada(valor: string | null): valor is string {
  return valor !== null && z.uuid().safeParse(valor).success;
}

export function criarChamada(): Promise<Chamada> {
  return request("/rooms", Chamada, { method: "POST" });
}

export function lerChamada(id: string, signal?: AbortSignal): Promise<Chamada> {
  if (!isIdChamada(id)) throw new Error("id de chamada inválido");
  return request(`/rooms/${id}`, Chamada, signal ? { signal } : {});
}

export function convidar(id: string): Promise<Convite> {
  if (!isIdChamada(id)) throw new Error("id de chamada inválido");
  return request(`/rooms/${id}/invites`, Convite, { method: "POST" });
}

export async function aceitarConvite(token: string): Promise<string> {
  if (!isTokenConvite(token)) throw new Error("convite inválido");
  const resposta = await request("/rooms/invites/accept", Aceite, { method: "POST", json: { token } });
  return resposta.call_id;
}

export function tokenDaSala(id: string): Promise<TokenSala> {
  if (!isIdChamada(id)) throw new Error("id de chamada inválido");
  return request(`/rooms/${id}/token`, TokenSala, { method: "POST" });
}

export function encerrarChamada(id: string): Promise<Chamada> {
  if (!isIdChamada(id)) throw new Error("id de chamada inválido");
  return request(`/rooms/${id}/end`, Chamada, { method: "POST" });
}
