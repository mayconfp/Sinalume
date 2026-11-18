/** Varredura de acessibilidade (axe, WCAG 2.2 AA) no build, em navegador real (contraste incluído). */
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { criarConta, entrar, esperarAvatarPronto } from "./apoio.mjs";

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function violacoes(page) {
  // O iframe do avatar é de outra origem (conteúdo do Unity); o axe confere a nossa página.
  const resultado = await new AxeBuilder({ page }).withTags(TAGS).exclude("iframe").analyze();
  return resultado.violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

for (const caminho of ["/entrar", "/cadastro", "/termos", "/creditos"]) {
  test(`sem violações de acessibilidade em ${caminho}`, async ({ page }) => {
    await page.goto(caminho);
    await page.getByRole("heading", { level: 1 }).waitFor();
    expect(await violacoes(page)).toEqual([]);
  });
}

test("sem violações de acessibilidade em /falar (desktop e celular)", async ({ page, request }) => {
  const conta = await criarConta(request);
  await entrar(page, conta);
  await esperarAvatarPronto(page);
  expect(await violacoes(page)).toEqual([]);
  await page.setViewportSize({ width: 360, height: 780 });
  expect(await violacoes(page)).toEqual([]);
});

test("tela Falar inteira por teclado: pular para o conteúdo, Gravar e Parar", async ({ page, request }) => {
  const conta = await criarConta(request);
  await entrar(page, conta);
  await esperarAvatarPronto(page);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Pular para o conteúdo" })).toBeFocused();
  const gravar = page.getByRole("button", { name: "Gravar" });
  await gravar.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("button", { name: "Parar" })).toBeFocused();
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Gravar" })).toBeVisible();
});
