/**
 * Segurança no build de produção servido pela API (docs/architecture.md).
 * A rota de voz é simulada (sem modelos); login, sessão, CSP, headers e player são reais.
 */
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { expect, test } from "@playwright/test";

import {
  coletarConsole,
  criarConta,
  entrar,
  esperarAvatarPronto,
  framePlayer,
  gravarEParar,
  instalarColetores,
  mensagemEsperada,
  PLAYER,
  simularVoz,
} from "./apoio.mjs";

const XSS = '<script>window.__xss=1</script><img src=x onerror="window.__xss=2">girassol-secreto';
const RESULTADO = { texto: XSS, glosa: "EU IR [PONTO]", tokens: ["EU", "IR", "[PONTO]"], modo: "regras", duracao_segundos: 2 };
const DIST = fileURLToPath(new URL("../dist/", import.meta.url));

function diretivas(csp) {
  return Object.fromEntries(
    csp
      .split(";")
      .map((parte) => parte.trim())
      .filter(Boolean)
      .map((parte) => {
        const [nome, ...valores] = parte.split(/\s+/);
        return [nome, valores.join(" ")];
      }),
  );
}

let conta;
test.beforeAll(async ({ request }) => {
  conta = await criarConta(request);
});

test.describe("headers e CSP do build", () => {
  for (const caminho of ["/", "/falar", "/sinais", "/entrar"]) {
    test(`headers de segurança em ${caminho}`, async ({ request }) => {
      const resposta = await request.get(caminho);
      expect(resposta.status()).toBe(200);
      const h = resposta.headers();
      const csp = diretivas(h["content-security-policy"]);
      expect(csp["default-src"]).toBe("'none'");
      expect(csp["script-src"]).toMatch(/^'nonce-[A-Za-z0-9_-]{16,}'$/);
      expect(csp["frame-src"]).toBe(PLAYER);
      expect(csp["frame-ancestors"]).toBe("'none'");
      expect(csp["form-action"]).toBe("'none'");
      expect(csp["worker-src"]).toBe("'self'");
      expect(csp["object-src"]).toBe("'none'");
      expect(csp["base-uri"]).toBe("'none'");
      expect(csp["require-trusted-types-for"]).toBe("'script'");
      expect(csp["trusted-types"]).toBe("signs-worker");
      expect(h["content-security-policy"]).not.toMatch(/unsafe|data:/);
      expect(h["strict-transport-security"]).toContain("max-age=");
      expect(h["x-content-type-options"]).toBe("nosniff");
      expect(h["x-frame-options"]).toBe("DENY");
      expect(h["referrer-policy"]).toBe("same-origin");
      expect(h["cross-origin-opener-policy"]).toBe("same-origin");
      expect(h["cross-origin-resource-policy"]).toBe("same-origin");
      expect(h["permissions-policy"]).toContain("microphone=(self)");
      expect(h["permissions-policy"]).toContain("camera=(self)");
      expect(h["permissions-policy"]).toContain("geolocation=()");
      expect(h["cache-control"]).toBe("no-store");
      expect(h.server).toBeUndefined();
    });
  }

  test("nonce novo a cada requisição e igual ao dos scripts", async ({ request }) => {
    const nonces = [];
    for (let i = 0; i < 2; i += 1) {
      const resposta = await request.get("/falar");
      const nonce = /'nonce-([A-Za-z0-9_-]+)'/.exec(resposta.headers()["content-security-policy"])?.[1];
      const html = await resposta.text();
      expect(html).toContain(`nonce="${nonce}"`);
      expect(html).not.toContain("__CSP_NONCE__");
      nonces.push(nonce);
    }
    expect(nonces[0]).not.toBe(nonces[1]);
  });

  test("404 e assets também com headers; asset com cache longo", async ({ request }) => {
    const naoExiste = await request.get("/nao-existe");
    expect(naoExiste.status()).toBe(404);
    expect(naoExiste.headers()["x-content-type-options"]).toBe("nosniff");
    const js = readdirSync(`${DIST}assets`).find((nome) => nome.endsWith(".js"));
    const asset = await request.get(`/assets/${js}`);
    expect(asset.status()).toBe(200);
    expect(asset.headers()["cache-control"]).toBe("public, max-age=31536000, immutable");
  });

  test("sem source maps no build nem servidos", async ({ request }) => {
    for (const nome of readdirSync(`${DIST}assets`)) {
      expect(nome.endsWith(".map")).toBe(false);
      if (nome.endsWith(".js") || nome.endsWith(".css")) {
        expect(readFileSync(`${DIST}assets/${nome}`, "utf8")).not.toContain("sourceMappingURL");
        expect((await request.get(`/assets/${nome}.map`)).status()).toBe(404);
      }
    }
  });
});

test.describe("fluxo na tela Falar", () => {
  test("XSS só como texto, sem violação de CSP/Trusted Types, sem palavra no console, nada guardado", async ({ page, context }) => {
    await instalarColetores(context);
    const consoleMsgs = coletarConsole(page);
    await simularVoz(page, RESULTADO);
    page.on("dialog", (dialogo) => {
      throw new Error(`diálogo inesperado: ${dialogo.message()}`);
    });

    await entrar(page, conta);
    await esperarAvatarPronto(page);
    expect(await page.evaluate(() => window.__chamadasMicrofone)).toBe(0); // microfone só no clique

    await gravarEParar(page);
    await expect(page.getByText(XSS)).toBeVisible();
    await expect(page.locator("img[src='x']")).toHaveCount(0);
    expect(await page.evaluate(() => window.__xss)).toBeUndefined();
    await expect(page.getByText(/^Sinalizando/)).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText("Toque em Gravar e fale")).toBeVisible({ timeout: 120_000 });

    // Microfone: pedido uma vez (no clique) e solto depois de Parar.
    expect(await page.evaluate(() => window.__chamadasMicrofone)).toBe(1);
    expect(await page.evaluate(() => window.__tracks.every((track) => track.readyState === "ended"))).toBe(true);

    // Nenhuma violação de CSP/Trusted Types no app nem no player.
    for (const frame of page.frames()) {
      expect(await frame.evaluate(() => window.__violacoes ?? []), frame.url()).toEqual([]);
    }
    const problemas = consoleMsgs.filter(
      (m) => (m.tipo === "error" || m.tipo === "pageerror" || /Content Security Policy|Trusted Type/i.test(m.texto)) && !mensagemEsperada(m),
    );
    expect(problemas).toEqual([]);
    // Nenhuma palavra da conversa no console (nem do app, nem do Unity no player).
    expect(consoleMsgs.filter((m) => /girassol|MERCADO|\bEU\b|\[PONTO\]/.test(m.texto))).toEqual([]);

    // Nada da conversa guardado no navegador (app).
    const app = await page.evaluate(async () => ({
      local: localStorage.length,
      session: sessionStorage.length,
      bancos: (await indexedDB.databases()).length,
      caches: (await caches.keys()).length,
      workers: (await navigator.serviceWorker.getRegistrations()).length,
    }));
    expect(app).toEqual({ local: 0, session: 0, bancos: 0, caches: 0, workers: 0 });

    // Player: nenhum sinal no cache do Unity (só os arquivos do build).
    const player = framePlayer(page);
    const urls = await player.evaluate(
      () =>
        new Promise((resolve) => {
          const pedido = indexedDB.open("UnityCache");
          pedido.onerror = () => resolve([]);
          pedido.onsuccess = () => {
            const db = pedido.result;
            if (!db.objectStoreNames.contains("XMLHttpRequest")) {
              db.close();
              resolve([]);
              return;
            }
            const todas = db.transaction("XMLHttpRequest").objectStore("XMLHttpRequest").getAllKeys();
            todas.onsuccess = () => {
              db.close();
              resolve(todas.result.map(String));
            };
          };
        }),
    );
    expect(urls.filter((url) => url.includes("/bundles/"))).toEqual([]);
  });

  test("glosa fora do alfabeto não chega ao player", async ({ page, context }) => {
    await instalarColetores(context);
    await simularVoz(page, { ...RESULTADO, glosa: "<b>", tokens: ["<b>"] });
    await entrar(page, conta);
    await esperarAvatarPronto(page);
    await gravarEParar(page);
    await expect(page.getByRole("status")).toContainText("Algo deu errado no servidor");
    const recebidas = await framePlayer(page).evaluate(() => window.__mensagens);
    expect(recebidas.filter((m) => m.data?.tipo === "glosa")).toEqual([]);
  });

  test("postMessage de origem ou janela errada é ignorado, nos dois sentidos", async ({ page, context }) => {
    await instalarColetores(context);
    await entrar(page, conta);
    await esperarAvatarPronto(page);
    // App: mensagem da própria janela (origem do app, não do player) fingindo ser o player.
    await page.evaluate(() => {
      window.postMessage({ tipo: "estado", tocando: true }, window.location.origin);
      window.postMessage({ tipo: "erro", codigo: "x" }, window.location.origin);
    });
    // Player: mensagem com campo a mais (fora do schema estrito do app).
    await framePlayer(page).evaluate((app) => {
      window.parent.postMessage({ tipo: "estado", tocando: true, extra: "<script>" }, app);
    }, "http://localhost:8000");
    // Player: glosa vinda da própria janela do player (não do app).
    await framePlayer(page).evaluate(() => {
      window.postMessage({ tipo: "glosa", texto: "EU" }, window.location.origin);
    });
    await page.waitForTimeout(1500);
    await expect(page.getByRole("status")).toHaveText("Toque em Gravar e fale");
  });

  test("iframe do player isolado", async ({ page }) => {
    await entrar(page, conta);
    const iframe = page.getByTitle("Avatar sinalizando em Libras");
    await expect(iframe).toHaveAttribute("src", `${PLAYER}/`);
    await expect(iframe).toHaveAttribute("sandbox", "allow-scripts allow-same-origin");
    await expect(iframe).toHaveAttribute("allow", "");
    await expect(iframe).toHaveAttribute("referrerpolicy", "no-referrer");
  });

  test("next externo depois do login termina numa rota interna", async ({ page }) => {
    await entrar(page, conta, "/entrar?next=%2F%2Fevil.com");
    await page.waitForURL("**/falar");
    expect(new URL(page.url()).origin).toBe("http://localhost:8000");
  });

  test("sair limpa a transcrição e o voltar do navegador não a mostra", async ({ page }) => {
    await simularVoz(page, RESULTADO);
    await entrar(page, conta);
    await esperarAvatarPronto(page);
    await gravarEParar(page);
    await expect(page.getByText(XSS)).toBeVisible();
    await page.getByRole("button", { name: "Sair" }).click();
    await page.waitForURL("**/entrar");
    await page.goBack();
    await expect(page.getByText(XSS)).toHaveCount(0);
  });
});
