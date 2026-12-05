/** Ajudas dos testes E2E: conta de teste (cadastro + link do Mailpit), login e coletores. */
import { randomBytes } from "node:crypto";

import { expect } from "@playwright/test";

export const APP = "http://localhost:8000";
export const PLAYER = "http://127.0.0.1:8001";
const MAILPIT = "http://127.0.0.1:8025";

/** Cria e confirma uma conta pelo fluxo real da API (o e-mail chega no Mailpit de desenvolvimento). */
export async function criarConta(request) {
  const email = `e2e-${randomBytes(5).toString("hex")}@exemplo.com`;
  const senha = randomBytes(12).toString("base64url");
  const cadastro = await request.post(`${APP}/auth/register`, {
    headers: { Origin: APP },
    data: { email, password: senha, accept_terms: true, adult_declaration: true },
  });
  expect(cadastro.status()).toBe(202);
  let token = null;
  for (let tentativa = 0; tentativa < 30 && token === null; tentativa += 1) {
    const busca = await (await request.get(`${MAILPIT}/api/v1/search`, { params: { query: `to:${email}` } })).json();
    if (busca.messages_count > 0) {
      const mensagem = await (await request.get(`${MAILPIT}/api/v1/message/${busca.messages[0].ID}`)).json();
      token = /#token=([A-Za-z0-9_-]+)/.exec(mensagem.Text)?.[1] ?? null;
    } else {
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }
  expect(token).not.toBeNull();
  const confirmacao = await request.post(`${APP}/auth/verify-email`, { headers: { Origin: APP }, data: { token } });
  expect(confirmacao.status()).toBe(200);
  return { email, senha };
}

export async function entrar(page, conta, caminho = "/entrar") {
  await page.goto(caminho);
  await page.getByLabel("E-mail").fill(conta.email);
  await page.getByLabel("Senha", { exact: true }).fill(conta.senha);
  await page.getByRole("button", { name: "Entrar" }).click();
}

export async function esperarAvatarPronto(page) {
  await page.getByText("Toque em Gravar e fale").waitFor({ timeout: 180_000 });
}

/**
 * Antes de qualquer script da página (em todas as janelas, inclusive o iframe do player):
 * - guarda as violações de CSP e de Trusted Types;
 * - conta as chamadas a getUserMedia e guarda as tracks, para conferir que foram encerradas;
 * - no player, guarda as mensagens recebidas.
 */
export async function instalarColetores(context) {
  await context.addInitScript(() => {
    window.__violacoes = [];
    document.addEventListener("securitypolicyviolation", (evento) => {
      window.__violacoes.push(`${evento.violatedDirective} ${evento.blockedURI}`);
    });
    window.__mensagens = [];
    window.addEventListener("message", (evento) => {
      window.__mensagens.push({ origin: evento.origin, data: evento.data });
    });
    window.__chamadasMicrofone = 0;
    window.__tracks = [];
    if (navigator.mediaDevices?.getUserMedia) {
      const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async (restricoes) => {
        window.__chamadasMicrofone += 1;
        const fluxo = await original(restricoes);
        window.__tracks.push(...fluxo.getTracks());
        return fluxo;
      };
    }
  });
}

/** Mensagens do console (app e player), para conferir que nenhuma palavra da conversa aparece. */
export function coletarConsole(page) {
  const mensagens = [];
  page.on("console", (mensagem) =>
    mensagens.push({ tipo: mensagem.type(), texto: mensagem.text(), url: mensagem.location().url ?? "" }),
  );
  page.on("pageerror", (erro) => mensagens.push({ tipo: "pageerror", texto: String(erro), url: "" }));
  return mensagens;
}

/**
 * Mensagens esperadas no console:
 * - a política do player bloqueia o acelerômetro que o Unity tenta usar;
 * - sinal que não existe na pasta de sinais vira 404 no servidor do player (o player soletra a
 *   palavra). No CI a pasta fica vazia, então todo sinal pedido cai aqui. Só vale para /bundles/.
 */
export function mensagemEsperada(mensagem) {
  if (/Permissions policy violation: accelerometer/.test(mensagem.texto)) return true;
  return /status of 404/.test(mensagem.texto) && mensagem.url.startsWith(`${PLAYER}/bundles/BR/`);
}

export function framePlayer(page) {
  return page.frames().find((frame) => frame.url().startsWith(PLAYER));
}

/** Resposta simulada da rota de voz (os testes de segurança não dependem dos modelos). */
export function simularVoz(page, corpo) {
  return page.route("**/speech/gloss", (rota) =>
    rota.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(corpo) }),
  );
}

export async function gravarEParar(page, segundos = 1.5) {
  await page.getByRole("button", { name: "Gravar" }).click();
  await page.getByText(/Gravando 0:0/).waitFor();
  await page.waitForTimeout(segundos * 1000);
  await page.getByRole("button", { name: "Parar" }).click();
}
