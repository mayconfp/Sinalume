import { z } from "../lib/zod";
import { request } from "./client";

const Mensagem = z.object({ detail: z.string().max(500) });
const LoginResposta = z.object({ detail: z.string().max(500), next: z.string().max(512) });
export const Usuario = z.object({
  id: z.uuid(),
  role: z.enum(["USER", "REVIEWER", "ADMIN"]),
  email: z.string().max(320),
  email_verified: z.boolean(),
  created_at: z.string().max(64),
});
export type Usuario = z.infer<typeof Usuario>;

export async function cadastrar(email: string, senha: string): Promise<void> {
  await request("/auth/register", Mensagem, {
    method: "POST",
    json: { email, password: senha, accept_terms: true, adult_declaration: true },
  });
}

export async function confirmarEmail(token: string): Promise<void> {
  await request("/auth/verify-email", Mensagem, { method: "POST", json: { token } });
}

/** Devolve o `next` do backend (que já é só caminho interno; o front confere de novo). */
export async function entrar(email: string, senha: string, next: string | null): Promise<string> {
  const json = next === null ? { email, password: senha } : { email, password: senha, next };
  const resposta = await request("/auth/login", LoginResposta, { method: "POST", json });
  return resposta.next;
}

export async function sair(): Promise<void> {
  await request("/auth/logout", Mensagem, { method: "POST" });
}

export async function usuarioAtual(signal?: AbortSignal): Promise<Usuario> {
  return request("/auth/me", Usuario, signal ? { signal } : {});
}
