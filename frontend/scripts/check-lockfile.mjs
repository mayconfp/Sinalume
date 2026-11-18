/**
 * Confere o package-lock.json: todo pacote vem do registro oficial do npm e tem integrity sha512.
 * Pega dependência de git, tarball solto ou outro registro. Sem dependências.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export const REGISTRY = "https://registry.npmjs.org/";

/** @param {{packages?: Record<string, {resolved?: string, integrity?: string, link?: boolean}>}} lock */
export function lockfileProblems(lock) {
  const problems = [];
  for (const [path, entry] of Object.entries(lock.packages ?? {})) {
    if (path === "" || entry.link) continue;
    if (!entry.resolved?.startsWith(REGISTRY)) problems.push(`${path}: origem fora do registro (${entry.resolved ?? "sem resolved"})`);
    if (!entry.integrity?.startsWith("sha512-")) problems.push(`${path}: sem integrity sha512`);
  }
  return problems;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const lock = JSON.parse(readFileSync(new URL("../package-lock.json", import.meta.url), "utf8"));
  const problems = lockfileProblems(lock);
  for (const problem of problems) console.error(problem);
  console.log(problems.length === 0 ? `Lockfile ok: ${Object.keys(lock.packages).length - 1} pacotes do registro oficial.` : "Lockfile com problemas.");
  process.exitCode = problems.length === 0 ? 0 : 1;
}
