/**
 * CSP só para o servidor de desenvolvimento (Report-Only: avisa no console sem quebrar o HMR).
 * O CSP que vale é o do build, servido pela API (backend/src/web/frontend.py), e é ele que os testes
 * de segurança conferem. Aqui só trocamos os placeholders do index.html por um nonce novo a cada
 * requisição e pela origem do player.
 */
import { randomBytes } from "node:crypto";

export const NONCE_PLACEHOLDER = "__CSP_NONCE__";
export const PLAYER_ORIGIN_PLACEHOLDER = "__PLAYER_ORIGIN__";

/** @param {string} nonce @param {string} playerOrigin */
export function devCsp(nonce, playerOrigin) {
  return [
    "default-src 'none'",
    `script-src 'nonce-${nonce}'`,
    `style-src 'self' 'nonce-${nonce}'`,
    "font-src 'self'",
    "img-src 'self'",
    // HMR do Vite em desenvolvimento.
    "connect-src 'self' ws://localhost:5173",
    `frame-src ${playerOrigin}`,
    "media-src 'none'",
    "worker-src 'self'",
    "manifest-src 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
    "require-trusted-types-for 'script'",
    "trusted-types signs-worker",
  ].join("; ");
}

/** @param {string} playerOrigin @returns {import("vite").Plugin} */
export function cspDevPlugin(playerOrigin) {
  return {
    name: "sinalume-csp-dev",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((_request, response, next) => {
        const nonce = randomBytes(16).toString("base64url");
        const originalEnd = response.end.bind(response);
        response.end = (chunk, ...rest) => {
          const type = String(response.getHeader("content-type") ?? "");
          if (type.startsWith("text/html") && (typeof chunk === "string" || Buffer.isBuffer(chunk))) {
            const page = chunk
              .toString()
              .replaceAll(NONCE_PLACEHOLDER, nonce)
              .replaceAll(PLAYER_ORIGIN_PLACEHOLDER, playerOrigin);
            response.setHeader("Content-Security-Policy-Report-Only", devCsp(nonce, playerOrigin));
            response.setHeader("Content-Length", Buffer.byteLength(page));
            return originalEnd(page, ...rest);
          }
          return originalEnd(chunk, ...rest);
        };
        next();
      });
    },
  };
}
