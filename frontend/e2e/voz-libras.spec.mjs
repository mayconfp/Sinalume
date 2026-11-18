/**
 * Ponta a ponta com o sistema real (só local): fala real (E2E_AUDIO_WAV) → Whisper → glosa → avatar.
 * Precisa dos modelos, dos sinais e do build do player; rode com E2E_VOZ=1 (a API carrega os modelos).
 */
import { existsSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { AUDIO_WAV } from "../playwright.config.mjs";
import { criarConta, entrar, esperarAvatarPronto } from "./apoio.mjs";

test.skip(!process.env.E2E_VOZ, "rode com E2E_VOZ=1 (precisa dos modelos)");
test.skip(!AUDIO_WAV || !existsSync(AUDIO_WAV), "defina E2E_AUDIO_WAV no .env com um WAV de fala real");

test("fala → transcrição → glosa → avatar termina de sinalizar", async ({ page, request }) => {
  test.setTimeout(300_000);
  const conta = await criarConta(request);
  await entrar(page, conta);
  await esperarAvatarPronto(page);

  await page.getByRole("button", { name: "Gravar" }).click();
  await page.getByText(/Gravando 0:0/).waitFor();
  await page.waitForTimeout(15_000); // a gravação de teste tem ~14 s
  await page.getByRole("button", { name: "Parar" }).click();

  const fala = page.locator("section[aria-label='Conversa'] p").first();
  await expect(fala).not.toHaveText("A sua fala aparece aqui.", { timeout: 90_000 });
  expect((await fala.textContent())?.length).toBeGreaterThan(5);
  const sinais = page.locator("section[aria-label='Conversa'] ol li");
  expect(await sinais.count()).toBeGreaterThan(0);

  // O fim confiável é o player avisar tocando=false depois de ter tocado.
  await expect(page.getByText(/^Sinalizando/)).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Toque em Gravar e fale")).toBeVisible({ timeout: 240_000 });
});
