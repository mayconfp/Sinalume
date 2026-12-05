/**
 * Sinais no build de produção servido pela API (docs/machine-learning.md), com a câmera falsa do Chrome.
 * Confere na prática a exceção do 'wasm-unsafe-eval': o worker carrega o MediaPipe com o CSP próprio, sem
 * violação de CSP nem de Trusted Types, sem nenhuma requisição para fora da origem, e a câmera é solta.
 */
import { readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { expect, test } from "@playwright/test";

import { APP, coletarConsole, criarConta, entrar, instalarColetores, PLAYER } from "./apoio.mjs";

const DIST = fileURLToPath(new URL("../dist/", import.meta.url));

let conta;
test.beforeAll(async ({ request }) => {
  conta = await criarConta(request);
});

test("o worker dos sinais tem o CSP próprio, e só ele", async ({ request }) => {
  const worker = readdirSync(`${DIST}assets`).find((nome) => /^signs-worker-[A-Za-z0-9_-]{8,}\.js$/.test(nome));
  expect(worker, "o build precisa ter o worker dos sinais").toBeTruthy();
  const resposta = await request.get(`/assets/${worker}`);
  expect(resposta.status()).toBe(200);
  const csp = resposta.headers()["content-security-policy"];
  expect(csp).toBe("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; base-uri 'none'");
  const pagina = await request.get("/sinalizar");
  expect(pagina.headers()["content-security-policy"]).not.toContain("wasm-unsafe-eval");
  const wasm = readdirSync(`${DIST}assets`).find((nome) => nome.endsWith(".wasm"));
  expect((await request.get(`/assets/${wasm}`)).headers()["content-type"]).toBe("application/wasm");
});

test("a câmera liga no clique, o MediaPipe carrega com o CSP real e a câmera é solta ao desligar", async ({ page, context }) => {
  test.setTimeout(420_000); // MediaPipe em CPU e swiftshader: lento em máquina carregada
  await instalarColetores(context);
  const consoleMsgs = coletarConsole(page);

  await entrar(page, conta);
  await page.getByRole("link", { name: "Sinalizar" }).click();
  await page.waitForURL(`${APP}/sinalizar`);
  // A tela Falar, aberta depois do login, carrega o iframe do avatar na origem separada do player (legítima,
  // conferida em seguranca.spec.mjs); ele pode terminar de carregar já na tela Sinalizar, inclusive com URLs
  // blob: dessa origem. Qualquer outra origem é proibida.
  const permitidas = [APP, PLAYER, `blob:${APP}`, `blob:${PLAYER}`];
  const externas = [];
  page.on("request", (requisicao) => {
    const url = requisicao.url();
    if (!permitidas.some((origem) => url === origem || url.startsWith(`${origem}/`))) externas.push(url);
  });
  const ligar = page.getByRole("button", { name: "Ligar câmera" });
  await expect(ligar).toBeVisible();
  expect(await page.evaluate(() => window.__chamadasMicrofone)).toBe(0); // câmera só no clique

  await ligar.click();
  await expect(page.getByRole("status")).toContainText("Câmera ligada", { timeout: 240_000 });
  expect(await page.evaluate(() => window.__chamadasMicrofone)).toBe(1);
  expect(await page.evaluate(() => window.__tracks.every((t) => t.kind === "video"))).toBe(true); // sem áudio

  // dispatchEvent: o vídeo emulado (swiftshader) e o MediaPipe em CPU deixam a checagem de "estável" do
  // click() lenta demais numa máquina carregada; aqui o que se confere é a câmera solta, não o botão.
  await page.getByRole("button", { name: "Desligar câmera" }).dispatchEvent("click");
  await expect(page.getByRole("button", { name: "Ligar câmera" })).toBeVisible({ timeout: 60_000 });
  expect(await page.evaluate(() => window.__tracks.every((t) => t.readyState === "ended"))).toBe(true);

  expect(await page.evaluate(() => window.__violacoes)).toEqual([]);
  expect(externas, "nenhuma requisição para fora da origem (o registro de uso do MediaPipe fica bloqueado)").toEqual([]);
  // O WebAssembly do MediaPipe escreve este aviso informativo no stderr, que vira console.error no worker.
  // Só esse texto exato, vindo do módulo do MediaPipe, é aceito; qualquer outro erro continua falhando.
  const avisoDoMediaPipe = (m) =>
    m.texto === "INFO: Created TensorFlow Lite XNNPACK delegate for CPU." &&
    m.url.startsWith(`${APP}/assets/vision_wasm_module_internal-`) &&
    m.url.endsWith(".js");
  // Sem os modelos (ML_PRELOAD=false), GET /signs/pesos responde 503 e o Chrome registra o recurso que falhou;
  // o app volta ao POST /signs/classificar (docs/machine-learning.md). Só esse 503 exato é aceito.
  const semPesos = (m) =>
    m.url === `${APP}/signs/pesos` && m.texto === "Failed to load resource: the server responded with a status of 503 (Service Unavailable)";
  const problemas = consoleMsgs.filter(
    (m) =>
      (m.tipo === "error" || m.tipo === "pageerror" || /Content Security Policy|Trusted Type/i.test(m.texto)) &&
      !avisoDoMediaPipe(m) &&
      !semPesos(m),
  );
  expect(problemas).toEqual([]);
  // Nada guardado no navegador
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
});
