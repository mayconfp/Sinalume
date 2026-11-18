import js from "@eslint/js";
import jsxA11y from "eslint-plugin-jsx-a11y";
import react from "eslint-plugin-react";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

/**
 * Regras de segurança do front (docs/architecture.md). Todas como erro.
 * Um teste (src/security/lint.test.ts) falha se alguma for desligada.
 */
export const SECURITY_RULES = {
  "no-eval": "error",
  "no-implied-eval": "error",
  "no-new-func": "error",
  "no-script-url": "error",
  "no-console": "error",
  "react/no-danger": "error",
  "react/no-danger-with-children": "error",
  "react/jsx-no-script-url": "error",
  "react/jsx-no-target-blank": ["error", { allowReferrer: false, enforceDynamicLinks: "always" }],
  "react/iframe-missing-sandbox": "error",
  "no-restricted-globals": [
    "error",
    { name: "localStorage", message: "Nada do usuário fica no navegador." },
    { name: "sessionStorage", message: "Nada do usuário fica no navegador." },
    { name: "indexedDB", message: "Nada do usuário fica no navegador." },
    { name: "caches", message: "Sem Cache Storage nesta etapa." },
  ],
  "no-restricted-properties": [
    "error",
    { object: "window", property: "localStorage", message: "Nada do usuário fica no navegador." },
    { object: "window", property: "sessionStorage", message: "Nada do usuário fica no navegador." },
    { object: "window", property: "indexedDB", message: "Nada do usuário fica no navegador." },
    { object: "window", property: "caches", message: "Sem Cache Storage nesta etapa." },
    { object: "navigator", property: "serviceWorker", message: "Sem service worker nesta etapa." },
    { object: "document", property: "write", message: "Proibido: injeta HTML." },
    { object: "document", property: "writeln", message: "Proibido: injeta HTML." },
    { property: "innerHTML", message: "Proibido: texto sempre por JSX." },
    { property: "outerHTML", message: "Proibido: texto sempre por JSX." },
    { property: "insertAdjacentHTML", message: "Proibido: texto sempre por JSX." },
    { property: "srcdoc", message: "Proibido: injeta HTML." },
    { property: "createContextualFragment", message: "Proibido: injeta HTML." },
  ],
  "no-restricted-imports": [
    "error",
    { paths: [{ name: "zod", message: "Importe de src/lib/zod.ts (modo jitless, exigido pelo CSP)." }] },
  ],
  "no-restricted-syntax": [
    "error",
    {
      selector: "CallExpression[callee.property.name='postMessage'][arguments.1.value='*']",
      message: "postMessage com targetOrigin '*' é proibido: use a origem exata.",
    },
    {
      selector: "MemberExpression[object.type='MetaProperty'][property.name='env']",
      message: "Sem import.meta.env: a configuração pública vem do servidor (meta no index.html).",
    },
    {
      selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
      message: "Proibido: texto sempre por JSX.",
    },
  ],
};

export default tseslint.config(
  { ignores: ["dist", "node_modules", "playwright-report", "test-results", "sem-env"] },
  js.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    extends: [...tseslint.configs.strictTypeChecked],
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      "@typescript-eslint/no-implied-eval": "error",
      "@typescript-eslint/restrict-template-expressions": ["error", { allowNumber: true }],
    },
  },
  {
    files: ["**/*.tsx"],
    ...react.configs.flat.recommended,
    ...react.configs.flat["jsx-runtime"],
    settings: { react: { version: "19.3" } },
  },
  { files: ["**/*.tsx"], ...jsxA11y.flatConfigs.strict },
  { files: ["**/*.{ts,tsx}"], ...reactHooks.configs.flat.recommended },
  {
    // Arquivos que rodam no Node (configs e scripts): sem checagem de tipos.
    files: ["**/*.mjs"],
    languageOptions: {
      globals: { process: "readonly", Buffer: "readonly", console: "readonly", URL: "readonly" },
    },
  },
  {
    files: ["**/*.{ts,tsx,mjs}"],
    plugins: { react },
    rules: SECURITY_RULES,
  },
  {
    // Único lugar que importa o Zod direto (liga o modo jitless).
    files: ["src/lib/zod.ts"],
    rules: { "no-restricted-imports": "off" },
  },
  {
    // Testes usam URLs "javascript:" como dado malicioso de propósito (o teste de guarda confere
    // que a regra continua ligada no código do app).
    files: ["**/*.test.{ts,tsx,mjs}"],
    rules: { "no-script-url": "off" },
  },
  {
    // Testes E2E: o código de page.evaluate roda no navegador e inspeciona o armazenamento de
    // propósito (para provar que está vazio). O app continua com as regras.
    files: ["e2e/**/*.mjs"],
    languageOptions: {
      globals: {
        window: "readonly",
        document: "readonly",
        navigator: "readonly",
        localStorage: "readonly",
        sessionStorage: "readonly",
        indexedDB: "readonly",
        caches: "readonly",
        setTimeout: "readonly",
      },
    },
    rules: { "no-restricted-globals": "off", "no-restricted-properties": "off" },
  },
  {
    // Scripts de linha de comando podem escrever no terminal; o app nunca.
    files: ["scripts/**/*.mjs"],
    rules: { "no-console": "off" },
  },
);
