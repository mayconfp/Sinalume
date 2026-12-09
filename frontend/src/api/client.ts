/**
 * Cliente da API (fetch próprio). Regras (docs/architecture.md e 8.6):
 * - só caminhos internos /auth, /speech, /gloss, /signs, /translation, /assistente, /tts e /rooms: cookies e X-CSRF-Token nunca vão para outra origem;
 * - credentials "same-origin", redirect "error", timeout e cancelamento;
 * - X-CSRF-Token em todo método que altera estado;
 * - refresh serializado: um só por aba e, entre abas, dentro de um Web Lock (o backend trata dois
 *   refresh simultâneos como reuso e revoga a sessão inteira);
 * - toda resposta validada antes do uso (JSON por schema; binário por tipo, tamanho e formato); erros levam só status e código, nunca o corpo.
 */
import type { z } from "../lib/zod";

export const CSRF_COOKIE = "__Host-sl_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
const ALLOWED_PREFIXES = ["/auth/", "/speech/", "/gloss/", "/signs/", "/translation/", "/assistente/", "/tts/", "/rooms/"] as const;
// Coleções sem a barra final (POST /rooms cria uma chamada).
const EXACT_PATHS = new Set(["/rooms"]);
const NO_REFRESH = new Set(["/auth/login", "/auth/login/mfa", "/auth/register", "/auth/refresh", "/auth/verify-email"]);
export const DEFAULT_TIMEOUT_MS = 15_000;
const REFRESH_LOCK = "sinalume-refresh";

export type ErrorCode =
  | "rede"
  | "tempo"
  | "nao_autenticado"
  | "proibido"
  | "nao_encontrado"
  | "invalido"
  | "grande_demais"
  | "formato"
  | "muitas_tentativas"
  | "indisponivel"
  | "resposta_invalida"
  | "servidor";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: ErrorCode,
    readonly retryAfterSeconds: number | null = null,
  ) {
    super(`Erro da API: ${code} (${status})`);
    this.name = "ApiError";
  }
}

/** Só caminhos internos conhecidos. Qualquer URL absoluta ou estranha é recusada antes do fetch. */
export function assertInternalPath(path: string): void {
  const ok =
    (ALLOWED_PREFIXES.some((prefix) => path.startsWith(prefix)) || EXACT_PATHS.has(path)) &&
    !path.includes("//") &&
    !path.includes("..") &&
    !path.includes("\\") &&
    !path.includes(":") &&
    !path.includes("#") &&
    !/\s/.test(path);
  if (!ok) throw new Error("Caminho de API não permitido");
}

export function readCsrfToken(cookie: string = document.cookie): string | null {
  for (const part of cookie.split(";")) {
    const [name, ...value] = part.trim().split("=");
    if (name === CSRF_COOKIE) return value.join("=") || null;
  }
  return null;
}

function codeFor(status: number): ErrorCode {
  if (status === 400) return "invalido";
  if (status === 401) return "nao_autenticado";
  if (status === 403) return "proibido";
  if (status === 404) return "nao_encontrado";
  if (status === 409) return "invalido";
  if (status === 413) return "grande_demais";
  if (status === 415) return "formato";
  if (status === 422) return "invalido";
  if (status === 429) return "muitas_tentativas";
  if (status === 503) return "indisponivel";
  return "servidor";
}

function retryAfter(response: Response): number | null {
  const value = Number(response.headers.get("Retry-After"));
  return Number.isInteger(value) && value > 0 && value < 86_400 ? value : null;
}

export interface RequestOptions {
  method?: "GET" | "POST" | "DELETE";
  json?: unknown;
  body?: Blob;
  timeoutMs?: number;
  signal?: AbortSignal;
  /** Tipo aceito na resposta (padrão: application/json). */
  accept?: string;
}

type SessionExpiredListener = () => void;
let onSessionExpired: SessionExpiredListener = () => undefined;

/** O app avisa aqui quando a sessão acabou de vez (volta para Entrar e limpa a memória). */
export function setSessionExpiredListener(listener: SessionExpiredListener): void {
  onSessionExpired = listener;
}

async function send(path: string, options: RequestOptions): Promise<Response> {
  assertInternalPath(path);
  const method = options.method ?? "GET";
  const headers = new Headers({ Accept: options.accept ?? "application/json" });
  let body: BodyInit | undefined;
  if (options.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(options.json);
  } else if (options.body !== undefined) {
    headers.set("Content-Type", options.body.type || "application/octet-stream");
    body = options.body;
  }
  if (method !== "GET") {
    const csrf = readCsrfToken();
    if (csrf !== null) headers.set(CSRF_HEADER, csrf);
  }
  const timeout = AbortSignal.timeout(options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  const signal = options.signal ? AbortSignal.any([timeout, options.signal]) : timeout;
  try {
    return await fetch(path, {
      method,
      headers,
      body: body ?? null,
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
      signal,
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    if (timeout.aborted) throw new ApiError(0, "tempo");
    throw new ApiError(0, "rede");
  }
}

let refreshing: Promise<boolean> | null = null;

async function doRefresh(csrfAtFailure: string | null): Promise<boolean> {
  // Sem cookie de CSRF não há sessão para renovar: nem tenta (evita um 403 inútil a cada visita).
  if (csrfAtFailure === null && readCsrfToken() === null) return false;
  const run = async (): Promise<boolean> => {
    // Outra aba já renovou enquanto esperávamos o lock: o cookie de CSRF mudou.
    const current = readCsrfToken();
    if (current !== null && current !== csrfAtFailure) return true;
    try {
      const response = await send("/auth/refresh", { method: "POST" });
      return response.ok;
    } catch {
      return false;
    }
  };
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  return locks ? locks.request(REFRESH_LOCK, run) : run();
}

/** Um refresh por vez: todas as chamadas que receberam 401 esperam a mesma promessa. */
export function refreshSession(csrfAtFailure: string | null): Promise<boolean> {
  refreshing ??= doRefresh(csrfAtFailure).finally(() => {
    refreshing = null;
  });
  return refreshing;
}

/** Envia com o refresh da sessão; erro HTTP vira ApiError (só status e código). */
async function sendWithSession(path: string, options: RequestOptions): Promise<Response> {
  const csrfUsed = readCsrfToken();
  let response = await send(path, options);
  if (response.status === 401 && !NO_REFRESH.has(path)) {
    if (await refreshSession(csrfUsed)) {
      response = await send(path, options);
    }
    if (response.status === 401) {
      onSessionExpired();
    }
  }
  if (!response.ok) {
    throw new ApiError(response.status, codeFor(response.status), retryAfter(response));
  }
  return response;
}

export async function request<T>(path: string, schema: z.ZodType<T>, options: RequestOptions = {}): Promise<T> {
  const response = await sendWithSession(path, options);
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new ApiError(response.status, "resposta_invalida");
  }
  const parsed = schema.safeParse(data);
  if (!parsed.success) throw new ApiError(response.status, "resposta_invalida");
  return parsed.data;
}

export interface RespostaBinaria {
  /** Tipo exato esperado no Content-Type (sem parâmetros). */
  tipo: string;
  maxBytes: number;
  /** Conferência do formato pelos primeiros bytes (magic). */
  formatoOk: (dados: ArrayBuffer) => boolean;
}

/** Resposta binária (ex.: a voz em WAV): tipo, tamanho e formato conferidos antes do uso. */
export async function requestBytes(path: string, esperado: RespostaBinaria, options: RequestOptions = {}): Promise<ArrayBuffer> {
  const response = await sendWithSession(path, { ...options, accept: esperado.tipo });
  const tipo = (response.headers.get("Content-Type") ?? "").split(";")[0]?.trim().toLowerCase();
  const declarado = Number(response.headers.get("Content-Length") ?? "0");
  if (tipo !== esperado.tipo || declarado > esperado.maxBytes) {
    throw new ApiError(response.status, "resposta_invalida");
  }
  let dados: ArrayBuffer;
  try {
    dados = await response.arrayBuffer();
  } catch {
    throw new ApiError(response.status, "resposta_invalida");
  }
  if (dados.byteLength === 0 || dados.byteLength > esperado.maxBytes || !esperado.formatoOk(dados)) {
    throw new ApiError(response.status, "resposta_invalida");
  }
  return dados;
}

/** Só para os testes: zera o refresh em andamento. */
export function resetClientForTests(): void {
  refreshing = null;
  onSessionExpired = () => undefined;
}
