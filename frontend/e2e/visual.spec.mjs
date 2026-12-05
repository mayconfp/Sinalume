/**
 * Visual em qualquer aparelho (docs/architecture.md), no build servido pela API.
 *
 * Cada tela passa pelos 8 tamanhos e pelos 2 temas (claro e escuro). Em cada caso:
 * - nada passa da largura da tela: nem rolagem para o lado, nem elemento cortado na borda direita (a
 *   barra de navegação é fixa e não cria rolagem, então a borda é conferida elemento por elemento);
 * - o axe (WCAG 2.2 AA, contraste incluído) não acha violação;
 * - fica uma captura em test-results/visual/, para a revisão antes do commit (fora do git).
 *
 * Uma página só por tela: o tamanho e o tema mudam na mesma página, sem recarregar o avatar.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { criarConta, entrar } from "./apoio.mjs";

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const TAMANHOS = [
  [360, 740],
  [390, 844],
  [412, 915],
  [844, 390],
  [768, 1024],
  [1024, 768],
  [1440, 900],
  [1920, 1080],
];
const TEMAS = ["light", "dark"];
const SAIDA = "test-results/visual";

async function conferirEmTodosOsTamanhos(page, nome) {
  const problemas = [];
  for (const [largura, altura] of TAMANHOS) {
    await page.setViewportSize({ width: largura, height: altura });
    for (const tema of TEMAS) {
      await page.emulateMedia({ colorScheme: tema, reducedMotion: "reduce" });
      // Dois quadros e um respiro: com a máquina carregada (o avatar roda em WebGL por software), o axe
      // chegou a ler o contraste no meio da troca de tema.
      await page.evaluate(
        () => new Promise((pronto) => globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(pronto))),
      );
      await page.waitForTimeout(150);
      const caso = `${nome} ${largura}x${altura} ${tema}`;
      const { sobra, fora } = await page.evaluate(() => {
        const largura = window.innerWidth;
        const elementos = [...document.querySelectorAll("body *")].filter(
          (el) => el.getBoundingClientRect().right > largura + 0.5,
        );
        const nome = (el) => `${el.tagName.toLowerCase()}.${String(el.className).split(" ")[0]}`;
        return { sobra: document.documentElement.scrollWidth - largura, fora: elementos.slice(0, 4).map(nome) };
      });
      if (sobra > 0 || fora.length > 0) problemas.push(`${caso}: passa ${sobra}px da largura (${fora.join(", ")})`);
      const axe = await new AxeBuilder({ page }).withTags(TAGS).exclude("iframe").analyze();
      for (const v of axe.violations) {
        problemas.push(`${caso}: ${v.id} em ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
      }
      await page.screenshot({ path: `${SAIDA}/${nome}-${largura}x${altura}-${tema}.png` });
    }
  }
  return problemas;
}

for (const caminho of ["/entrar", "/cadastro", "/privacidade"]) {
  test(`visual de ${caminho}`, async ({ page }) => {
    await page.goto(caminho);
    await page.getByRole("heading", { level: 1 }).waitFor();
    expect(await conferirEmTodosOsTamanhos(page, caminho.slice(1))).toEqual([]);
  });
}

test.describe("telas de quem entrou", () => {
  let conta;

  test.beforeAll(async ({ request }) => {
    conta = await criarConta(request);
  });

  // Camarim, convite com QR e sala (câmera falsa do Chrome; ninguém do outro lado). Entra numa sala do
  // LiveKit de desenvolvimento, com a conta de teste.
  test("visual da chamada: camarim, convite e sala", async ({ page }) => {
    await entrar(page, conta);
    await expect(page).toHaveURL(/\/falar$/);
    await page.goto("/chamada");
    await page.getByRole("button", { name: "Nova chamada" }).click();
    await page.getByRole("button", { name: "Entrar na sala" }).waitFor();
    const problemas = await conferirEmTodosOsTamanhos(page, "chamada-camarim");
    await page.getByRole("button", { name: "Gerar link de convite" }).click();
    await page.getByRole("img", { name: "QR code com o link do convite" }).waitFor();
    await page.getByRole("button", { name: "Ver minha câmera" }).click();
    await page.getByText("Prévia da câmera ligada").waitFor();
    problemas.push(...(await conferirEmTodosOsTamanhos(page, "chamada-convite")));
    await page.getByRole("button", { name: "Entrar na sala" }).click();
    await page.getByText("Esperando a outra pessoa entrar.").waitFor({ timeout: 30_000 });
    problemas.push(...(await conferirEmTodosOsTamanhos(page, "chamada-sala")));
    await page.getByRole("button", { name: "Sair da sala" }).click();
    expect(problemas).toEqual([]);
  });

  for (const caminho of ["/conversa", "/falar", "/sinalizar", "/chamada", "/conta", "/conta/seguranca", "/sobre"]) {
    test(`visual de ${caminho}`, async ({ page }) => {
      await entrar(page, conta);
      await expect(page).toHaveURL(/\/falar$/);
      await page.goto(caminho);
      await page.getByRole("heading", { level: 1 }).waitFor();
      const nome = caminho.split("/").pop();
      expect(await conferirEmTodosOsTamanhos(page, nome)).toEqual([]);
    });
  }
});
