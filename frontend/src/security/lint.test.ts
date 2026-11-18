// @vitest-environment node
/**
 * As regras de segurança do lint não podem ser desligadas sem alguém perceber, e precisam
 * pegar de fato o código proibido.
 */
import { ESLint } from "eslint";
import { describe, expect, it, vi } from "vitest";

// O ESLint com tipos carrega o projeto TypeScript inteiro na primeira chamada.
vi.setConfig({ testTimeout: 60_000 });

const eslint = new ESLint();

const SECURITY_RULES = [
  "no-eval",
  "no-implied-eval",
  "no-new-func",
  "no-script-url",
  "no-console",
  "no-restricted-globals",
  "no-restricted-properties",
  "no-restricted-syntax",
  "no-restricted-imports",
  "react/no-danger",
  "react/no-danger-with-children",
  "react/jsx-no-script-url",
  "react/jsx-no-target-blank",
  "react/iframe-missing-sandbox",
  "@typescript-eslint/no-implied-eval",
];

function severity(value: unknown): number {
  const level: unknown = Array.isArray(value) ? value[0] : value;
  return level === "error" || level === 2 ? 2 : 0;
}

async function rulesHit(code: string, file = "src/App.tsx"): Promise<string[]> {
  const [result] = await eslint.lintText(code, { filePath: file });
  return (result?.messages ?? []).map((message) => message.ruleId ?? "");
}

const FORBIDDEN: [string, string, string][] = [
  ["dangerouslySetInnerHTML", `export const A = () => <div dangerouslySetInnerHTML={{ __html: "x" }} />;`, "react/no-danger"],
  ["innerHTML", `export function f(el: HTMLElement) { el.innerHTML = "x"; }`, "no-restricted-properties"],
  ["insertAdjacentHTML", `export function f(el: HTMLElement) { el.insertAdjacentHTML("beforeend", "x"); }`, "no-restricted-properties"],
  ["document.write", `export function f() { document.write("x"); }`, "no-restricted-properties"],
  ["eval", `export function f() { return eval("1"); }`, "no-eval"],
  ["new Function", `export function f() { return new Function("return 1"); }`, "no-new-func"],
  ["console", `export function f() { console.log("transcrição"); }`, "no-console"],
  ["localStorage", `export function f() { localStorage.setItem("a", "b"); }`, "no-restricted-globals"],
  ["sessionStorage", `export function f() { window.sessionStorage.clear(); }`, "no-restricted-properties"],
  ["indexedDB", `export function f() { return indexedDB.open("x"); }`, "no-restricted-globals"],
  ["service worker", `export function f() { return navigator.serviceWorker.register("/sw.js"); }`, "no-restricted-properties"],
  ["postMessage para qualquer origem", `export function f(w: Window) { w.postMessage("x", "*"); }`, "no-restricted-syntax"],
  ["import.meta.env", `export const x = import.meta.env.MODE;`, "no-restricted-syntax"],
  ["javascript: em href", `export const A = () => <a href="javascript:alert(1)">x</a>;`, "react/jsx-no-script-url"],
  ["target _blank sem noopener", `export const A = () => <a href="https://a.com" target="_blank">x</a>;`, "react/jsx-no-target-blank"],
  ["iframe sem sandbox", `export const A = () => <iframe src="https://a.com" title="x" />;`, "react/iframe-missing-sandbox"],
  ["zod direto", `import { z } from "zod"; export const s = z.string();`, "no-restricted-imports"],
];

describe("regras de segurança do lint", () => {
  it.each(["src/App.tsx", "src/lib/zod.ts"])("estão ligadas como erro em %s", async (file) => {
    const config = (await eslint.calculateConfigForFile(file)) as { rules: Record<string, unknown> };
    for (const rule of SECURITY_RULES) {
      if (file === "src/lib/zod.ts" && rule === "no-restricted-imports") continue;
      expect(severity(config.rules[rule]), rule).toBe(2);
    }
  });

  it.each(FORBIDDEN)("pegam %s", async (_name, code, rule) => {
    expect(await rulesHit(code)).toContain(rule);
  });
});
