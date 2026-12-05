/**
 * Extração no servidor com o aparelho lento (docs/balanceamento.md), no build servido pela API com os
 * modelos carregados (projeto "servidor", só local: precisa de ML_PRELOAD=true e dos .task do MediaPipe).
 * A CPU da página é limitada pelo DevTools para simular um aparelho fraco; a câmera é a falsa do Chrome.
 * Confere: sem pedido de permissão, o worker passa a extração para o servidor pelo WebSocket da mesma
 * origem (sem selo sobre a câmera; o lado aparece só no painel de diagnóstico), só JPEG reduzido vai e só os números voltam; desligar a chave volta ao
 * aparelho e fecha o canal; nenhuma violação de CSP e nada guardado no navegador.
 */
import { expect, test } from "@playwright/test";

import { APP, criarConta, entrar, instalarColetores } from "./apoio.mjs";

let conta;
test.beforeAll(async ({ request }) => {
  conta = await criarConta(request);
});

test("aparelho lento: a extração vai para o servidor e volta quando a pessoa desliga", async ({ page, context }) => {
  test.setTimeout(420_000);
  await instalarColetores(context);
  const sockets = [];
  page.on("websocket", (ws) => {
    const registro = { url: ws.url(), enviados: [], recebidos: [], fechado: false };
    ws.on("framesent", (q) => registro.enviados.push(q.payload));
    ws.on("framereceived", (q) => registro.recebidos.push(q.payload));
    ws.on("close", () => (registro.fechado = true));
    sockets.push(registro);
  });

  await entrar(page, conta);
  await page.getByRole("link", { name: "Sinalizar" }).click();
  await page.waitForURL(`${APP}/sinalizar`);
  const escolha = page.getByRole("checkbox", { name: "Usar o servidor quando o aparelho estiver lento" });
  await expect(escolha).toBeChecked();

  const cdp = await context.newCDPSession(page);
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 8 });
  await page.getByRole("button", { name: "Ligar câmera" }).click();
  const diagnostico = page.getByLabel("Diagnóstico");
  await expect(diagnostico).toContainText(/Extração\s*no servidor/, { timeout: 300_000 });
  await expect(page.getByText("Processando no servidor")).toHaveCount(0); // sem selo sobre a câmera
  await expect(page.getByRole("dialog")).toHaveCount(0); // nenhum pedido de permissão

  await expect.poll(() => sockets[0]?.recebidos.length ?? 0, { timeout: 60_000 }).toBeGreaterThan(5);
  const [canal] = sockets;
  expect(canal.url).toBe("ws://localhost:8000/signs/ao-vivo");
  for (const quadro of canal.enviados.slice(0, 5)) {
    expect(Buffer.isBuffer(quadro)).toBe(true);
    expect(quadro.subarray(0, 4).toString("latin1")).toBe("SQF1");
    expect([...quadro.subarray(12, 15)]).toEqual([0xff, 0xd8, 0xff]); // JPEG
    expect(quadro.length).toBeLessThanOrEqual(64 * 1024);
  }
  for (const resposta of canal.recebidos.slice(0, 5)) {
    expect(resposta.length).toBe(12 + 156 * 4); // só os números do quadro
    expect(resposta.subarray(0, 4).toString("latin1")).toBe("SPF1");
  }

  // A pessoa desliga: volta ao aparelho na hora e o canal fecha
  await escolha.dispatchEvent("click");
  await expect(diagnostico).toContainText(/Extração\s*no aparelho/, { timeout: 30_000 });
  await expect.poll(() => canal.fechado, { timeout: 30_000 }).toBe(true);
  await page.getByRole("button", { name: "Desligar câmera" }).dispatchEvent("click");

  expect(await page.evaluate(() => window.__violacoes)).toEqual([]);
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
});
