import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

import { cspDevPlugin, NONCE_PLACEHOLDER } from "./csp-dev-plugin.mjs";

// Origem do servidor do player no desenvolvimento (no build, a API injeta a origem configurada).
const DEV_PLAYER_ORIGIN = "http://127.0.0.1:8001";
const API = "http://127.0.0.1:8000";

// Só os caminhos da API vão para o backend, sem prefixo: o cookie de refresh tem Path=/auth.
// xfwd: manda o IP real em X-Forwarded-For (a API só confia nele vindo de 127.0.0.1).
// ws: o /signs/ao-vivo é WebSocket (extração no servidor, docs/balanceamento.md).
const apiProxy = Object.fromEntries(
  ["/auth", "/speech", "/gloss", "/signs", "/translation", "/assistente", "/tts", "/rooms", "/assets/mediapipe"].map((path) => [
    path,
    { target: API, xfwd: true, changeOrigin: false, ws: path === "/signs" },
  ]),
);

export default defineConfig({
  plugins: [react(), cspDevPlugin(DEV_PLAYER_ORIGIN)],
  // Pasta sem .env: o Vite nunca lê o .env da raiz (que tem segredos). Não existe variável VITE_.
  envDir: "./sem-env",
  html: { cspNonce: NONCE_PLACEHOLDER },
  server: {
    host: "localhost",
    port: 5173,
    strictPort: true,
    proxy: apiProxy,
  },
  preview: { host: "localhost", port: 4173, strictPort: true },
  // Worker dos sinais como módulo ES (carrega o WebAssembly do MediaPipe por import()); o nome do arquivo
  // (signs-worker-<hash>.js) é o que a API reconhece para dar a ele o CSP próprio.
  worker: { format: "es" },
  build: {
    sourcemap: false,
    // Fontes e ícones sempre como arquivo, nunca como data: (o CSP do app não aceita data:).
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}", "scripts/**/*.test.mjs"],
    css: { modules: { classNameStrategy: "non-scoped" } },
    // Fluxos longos (ativar o MFA) passavam de 5 s com a máquina carregada; o limite é por teste.
    testTimeout: 15_000,
  },
});
