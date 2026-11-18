/**
 * Política do npm audit (docs/architecture.md), sem dependências:
 * - qualquer alerta fora de audit-allowlist.json falha;
 * - entrada vencida (validade de no máximo 30 dias) falha;
 * - entrada que não aparece mais no audit é avisada, para ser removida.
 * O audit de produção (`npm audit --omit=dev`) roda à parte e não tem exceções.
 */
import { execSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const MAX_DAYS = 30;

/** Alertas de origem (com GHSA) por pacote vulnerável. */
export function advisoriesOf(audit) {
  const found = new Map();
  for (const [name, vulnerability] of Object.entries(audit.vulnerabilities ?? {})) {
    for (const via of vulnerability.via ?? []) {
      if (typeof via === "object" && typeof via.url === "string") {
        const ghsa = via.url.split("/").pop();
        found.set(`${ghsa}|${name}`, { ghsa, package: name, severity: via.severity, title: via.title });
      }
    }
  }
  return [...found.values()];
}

export function auditProblems(audit, allowlist, today = new Date()) {
  const problems = [];
  const warnings = [];
  const entries = new Map();
  for (const entry of allowlist.entries ?? []) {
    const expiresDay = new Date(`${entry.expires}T00:00:00Z`);
    const added = new Date(`${entry.added}T00:00:00Z`);
    if (Number.isNaN(expiresDay.getTime()) || Number.isNaN(added.getTime())) {
      problems.push(`${entry.ghsa}: datas inválidas na allowlist`);
      continue;
    }
    if ((expiresDay - added) / 86_400_000 > MAX_DAYS) problems.push(`${entry.ghsa}: validade maior que ${MAX_DAYS} dias`);
    // Vale até o fim do dia da validade.
    if (expiresDay.getTime() + 86_400_000 <= today.getTime()) problems.push(`${entry.ghsa}: exceção vencida em ${entry.expires}; revise`);
    entries.set(`${entry.ghsa}|${entry.package}`, entry);
  }
  const advisories = advisoriesOf(audit);
  for (const advisory of advisories) {
    if (!entries.has(`${advisory.ghsa}|${advisory.package}`)) {
      problems.push(`${advisory.ghsa} em ${advisory.package} (${advisory.severity}): ${advisory.title} — fora da allowlist`);
    }
  }
  const seen = new Set(advisories.map((advisory) => `${advisory.ghsa}|${advisory.package}`));
  for (const key of entries.keys()) {
    if (!seen.has(key)) warnings.push(`${key.replace("|", " em ")}: não aparece mais no audit; remova da allowlist`);
  }
  return { problems, warnings };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  let output;
  try {
    // Comando fixo, sem nenhum dado externo.
    output = execSync("npm audit --json", { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
  } catch (error) {
    output = error.stdout; // npm audit sai com código 1 quando há alertas
  }
  const audit = JSON.parse(output);
  const allowlist = JSON.parse(readFileSync(new URL("../audit-allowlist.json", import.meta.url), "utf8"));
  const { problems, warnings } = auditProblems(audit, allowlist);
  for (const warning of warnings) console.warn(`aviso: ${warning}`);
  for (const problem of problems) console.error(problem);
  console.log(problems.length === 0 ? "Audit ok: só alertas aprovados e dentro da validade." : "Audit com problemas.");
  process.exitCode = problems.length === 0 ? 0 : 1;
}
