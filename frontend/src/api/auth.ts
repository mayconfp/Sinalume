import { z } from "../lib/zod";
import { request } from "./client";

const Mensagem = z.object({ detail: z.string().max(500) });
const LoginResposta = z.object({ detail: z.string().max(500), next: z.string().max(512), mfa_required: z.boolean() });
export const Usuario = z.object({
  id: z.uuid(),
  role: z.enum(["USER", "REVIEWER", "ADMIN"]),
  email: z.string().max(320),
  email_verified: z.boolean(),
  mfa_enabled: z.boolean(),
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

/** Sempre a mesma resposta, exista ou não a conta (o backend responde depois de um tempo mínimo). */
export async function pedirNovaSenha(email: string): Promise<void> {
  await request("/auth/password/forgot", Mensagem, { method: "POST", json: { email } });
}

/** Token de uso único do link do e-mail. Depois do sucesso, todas as sessões da conta são encerradas. */
export async function redefinirSenha(token: string, senha: string): Promise<void> {
  await request("/auth/password/reset", Mensagem, { method: "POST", json: { token, new_password: senha } });
}

export interface ResultadoLogin {
  /** Caminho interno pedido pelo backend (o front confere de novo). */
  next: string;
  /** Senha certa, falta o código do aplicativo (segundo passo). */
  precisaCodigo: boolean;
}

export async function entrar(email: string, senha: string, next: string | null): Promise<ResultadoLogin> {
  const json = next === null ? { email, password: senha } : { email, password: senha, next };
  const resposta = await request("/auth/login", LoginResposta, { method: "POST", json });
  return { next: resposta.next, precisaCodigo: resposta.mfa_required };
}

/** Código do aplicativo (6 dígitos) ou de recuperação. */
export type SegundoFator = { code: string } | { recovery_code: string };

/** Segundo passo do login. O tíquete vai no cookie HttpOnly que o primeiro passo gravou. */
export async function entrarComCodigo(fator: SegundoFator): Promise<string> {
  const resposta = await request("/auth/login/mfa", LoginResposta, { method: "POST", json: fator });
  return resposta.next;
}

export async function sair(): Promise<void> {
  await request("/auth/logout", Mensagem, { method: "POST" });
}

export async function usuarioAtual(signal?: AbortSignal): Promise<Usuario> {
  return request("/auth/me", Usuario, signal ? { signal } : {});
}

// --- Verificação em duas etapas (MFA) --------------------------------------------------------------

const EstadoMfa = z.object({
  enabled: z.boolean(),
  pending: z.boolean(),
  recovery_codes_left: z.number().int().min(0).max(10),
});
export type EstadoMfa = z.infer<typeof EstadoMfa>;

const CadastroMfa = z.object({
  secret: z.string().regex(/^[A-Z2-7]{32}$/),
  otpauth_uri: z.string().max(512).startsWith("otpauth://totp/"),
  qr: z.array(z.string().regex(/^[01]{21,177}$/)).min(21).max(177),
});
export type CadastroMfa = z.infer<typeof CadastroMfa>;

const CodigosRecuperacao = z.object({
  detail: z.string().max(500),
  recovery_codes: z.array(z.string().regex(/^[A-Z2-7]{5}-[A-Z2-7]{5}$/)).length(10),
});

export async function estadoMfa(): Promise<EstadoMfa> {
  return request("/auth/mfa", EstadoMfa);
}

export async function iniciarMfa(senha: string): Promise<CadastroMfa> {
  return request("/auth/mfa/setup", CadastroMfa, { method: "POST", json: { password: senha } });
}

/** Devolve os códigos de recuperação, mostrados uma única vez. */
export async function ativarMfa(codigo: string): Promise<string[]> {
  const resposta = await request("/auth/mfa/enable", CodigosRecuperacao, { method: "POST", json: { code: codigo } });
  return resposta.recovery_codes;
}

export async function desativarMfa(senha: string, fator: SegundoFator): Promise<void> {
  await request("/auth/mfa/disable", Mensagem, { method: "POST", json: { password: senha, ...fator } });
}

export async function novosCodigos(senha: string, fator: SegundoFator): Promise<string[]> {
  const resposta = await request("/auth/mfa/recovery-codes", CodigosRecuperacao, {
    method: "POST",
    json: { password: senha, ...fator },
  });
  return resposta.recovery_codes;
}

/** Lê o que a pessoa digitou: 6 dígitos são código do app; 10 caracteres base32, de recuperação. */
export function lerSegundoFator(valor: string): SegundoFator | null {
  const limpo = valor.replace(/[\s-]/g, "").toUpperCase();
  if (/^\d{6}$/.test(limpo)) return { code: limpo };
  if (/^[A-Z2-7]{10}$/.test(limpo)) return { recovery_code: `${limpo.slice(0, 5)}-${limpo.slice(5)}` };
  return null;
}
