/**
 * Playwright no BUILD de produção, servido pela própria API (CSP, headers e nonce de verdade).
 * - Projeto "seguranca": headers, CSP/Trusted Types, XSS, postMessage, armazenamento, microfone e
 *   acessibilidade (axe). A rota de voz é simulada: não precisa dos modelos (roda no CI).
 * - Projeto "visual": capturas de cada tela nos 8 tamanhos e nos 2 temas, com axe (docs/architecture.md).
 * - Projeto "voz": ponta a ponta com o Whisper real e um WAV de fala (E2E_AUDIO_WAV); só local.
 * Navegador: o Chrome instalado (channel), sem baixar binários.
 * Antes: `npm run build` (o script test:e2e já faz).
 */
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { defineConfig } from "@playwright/test";

const raiz = fileURLToPath(new URL("..", import.meta.url));

function lerEnv() {
  const valores = {};
  const arquivo = `${raiz}.env`;
  if (!existsSync(arquivo)) return valores;
  for (const linha of readFileSync(arquivo, "utf8").split(/\r?\n/)) {
    const limpa = linha.trim();
    if (!limpa || limpa.startsWith("#") || !limpa.includes("=")) continue;
    const [chave, ...resto] = limpa.split("=");
    valores[chave.trim()] = resto.join("=").trim();
  }
  return valores;
}

const env = lerEnv();
const audio = process.env.E2E_AUDIO_WAV ?? env.E2E_AUDIO_WAV ?? "";
export const AUDIO_WAV = audio ? (audio.match(/^([A-Za-z]:|\/)/) ? audio : `${raiz}${audio}`) : "";
const voz = Boolean(process.env.E2E_VOZ) || Boolean(process.env.E2E_SERVIDOR);

export const APP = "http://localhost:8000";
export const PLAYER = "http://127.0.0.1:8001";

// Só nesta execução: a API serve o build e os limites de taxa ficam altos para os testes.
const apiEnv = {
  FRONTEND_DIST_DIR: `${raiz}frontend/dist`,
  PLAYER_ORIGIN: PLAYER,
  CORS_ALLOWED_ORIGINS: APP,
  APP_PUBLIC_URL: APP,
  FORWARDED_ALLOW_IPS: "",
  ML_PRELOAD: voz ? "true" : "false",
  RATE_LIMIT_DEFAULT: "2000/minute",
  AUTH_LOGIN_RATE_LIMIT: "1000/minute",
  AUTH_REGISTER_RATE_LIMIT: "1000/hour",
  SPEECH_RATE_LIMIT: "1000/minute",
  GLOSS_RATE_LIMIT: "1000/minute",
  PYTHONIOENCODING: "utf-8",
};

const microfoneFalso = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"];
const webgl = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"];

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.spec.mjs",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120_000,
  reporter: [["list"]],
  use: {
    baseURL: APP,
    channel: "chrome",
    headless: true,
    trace: "off",
    screenshot: "off",
    video: "off",
  },
  projects: [
    {
      name: "seguranca",
      testMatch: ["seguranca.spec.mjs", "acessibilidade.spec.mjs", "sinais.spec.mjs"],
      use: { launchOptions: { args: [...microfoneFalso, ...webgl] } },
    },
    {
      // Capturas nos 8 tamanhos e nos 2 temas, com axe; só local, para a revisão visual.
      name: "visual",
      testMatch: ["visual.spec.mjs"],
      use: { launchOptions: { args: [...microfoneFalso, ...webgl] } },
    },
    {
      // Extração no servidor com o aparelho lento (docs/balanceamento.md); só local, com os modelos
      // carregados (ML_PRELOAD=true): E2E_SERVIDOR=1 npx playwright test --project servidor.
      name: "servidor",
      testMatch: ["sinais-servidor.spec.mjs"],
      use: { launchOptions: { args: [...microfoneFalso, ...webgl] } },
    },
    {
      name: "voz",
      testMatch: ["voz-libras.spec.mjs"],
      use: {
        launchOptions: {
          args: [...microfoneFalso, ...(AUDIO_WAV ? [`--use-file-for-fake-audio-capture=${AUDIO_WAV}`] : []), ...webgl],
        },
      },
    },
  ],
  webServer: [
    {
      command: "uv run --frozen python -m scripts.run_api",
      cwd: `${raiz}backend`,
      url: `${APP}/healthz`,
      env: apiEnv,
      reuseExistingServer: !process.env.CI,
      timeout: 240_000,
    },
    {
      command: "uv run --frozen python -m scripts.run_player",
      cwd: `${raiz}backend`,
      url: `${PLAYER}/`,
      env: { PLAYER_APP_ORIGIN: APP, PYTHONIOENCODING: "utf-8" },
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
