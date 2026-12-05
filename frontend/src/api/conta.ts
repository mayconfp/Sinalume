/** Conta: senha, aparelhos conectados, exportar os dados e apagar a conta (backend: auth/). */
import { z } from "../lib/zod";
import type { SegundoFator } from "./auth";
import { request } from "./client";

const Mensagem = z.object({ detail: z.string().max(500) });
const Data = z.string().max(64);

export const Sessao = z.object({
  id: z.uuid(),
  created_at: Data,
  last_used_at: Data.nullable(),
  device_label: z.string().max(64).nullable(),
  current: z.boolean(),
});
export type Sessao = z.infer<typeof Sessao>;

/** O que o Sinalume guarda da pessoa (LGPD, art. 18). Conferido antes de virar arquivo. */
export const MeusDados = z.object({
  exported_at: Data,
  account: z.object({
    email: z.string().max(320),
    role: z.enum(["USER", "REVIEWER", "ADMIN"]),
    created_at: Data,
    email_verified_at: Data.nullable(),
    terms_version: z.string().max(32),
    terms_accepted_at: Data,
    adult_declared_at: Data,
    mfa_enabled_at: Data.nullable(),
  }),
  sessions: z.array(Sessao).max(100),
  calls: z
    .array(
      z.object({
        call_id: z.uuid(),
        role: z.string().max(16),
        created_at: Data,
        joined_at: Data.nullable(),
        left_at: Data.nullable(),
        ended_at: Data.nullable(),
      }),
    )
    .max(1_000),
  events: z.array(z.object({ action: z.string().max(40), created_at: Data })).max(1_000),
});
export type MeusDados = z.infer<typeof MeusDados>;

export function listarSessoes(signal?: AbortSignal): Promise<Sessao[]> {
  return request("/auth/sessions", z.array(Sessao).max(100), signal ? { signal } : {});
}

export async function encerrarSessao(id: string): Promise<void> {
  if (!z.uuid().safeParse(id).success) throw new Error("id de sessão inválido");
  await request(`/auth/sessions/${id}`, Mensagem, { method: "DELETE" });
}

export async function sairDeTodos(): Promise<void> {
  await request("/auth/logout-all", Mensagem, { method: "POST" });
}

/** Troca a senha: as outras sessões caem e esta recebe uma nova (cookies). */
// Ações sensíveis pedem a senha e, com a verificação em duas etapas ativa, também o código
// (docs/architecture.md). Sem o MFA, o fator é null e não vai no corpo.
export async function trocarSenha(atual: string, nova: string, fator: SegundoFator | null = null): Promise<void> {
  await request("/auth/password/change", Mensagem, {
    method: "POST",
    json: { current_password: atual, new_password: nova, ...fator },
  });
}

/** Os dados só saem com a senha (e o código, com o MFA); a pessoa recebe um aviso por e-mail. */
export function exportarDados(senha: string, fator: SegundoFator | null = null): Promise<MeusDados> {
  return request("/auth/account/export", MeusDados, { method: "POST", json: { password: senha, ...fator } });
}

export async function apagarConta(senha: string, fator: SegundoFator | null = null): Promise<void> {
  await request("/auth/account", Mensagem, { method: "DELETE", json: { password: senha, ...fator } });
}
