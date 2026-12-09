// @vitest-environment node
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import viteConfig from "../vite.config.mjs";
import { advisoriesOf, auditProblems } from "./audit-check.mjs";
import { lockfileProblems } from "./check-lockfile.mjs";

const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const npmrc = readFileSync(new URL("../.npmrc", import.meta.url), "utf8");

describe("servidor do Vite", () => {
  it("só escuta em localhost, porta fixa, nunca --host", () => {
    expect(viteConfig.server.host).toBe("localhost");
    expect(viteConfig.server.strictPort).toBe(true);
    expect(viteConfig.server.allowedHosts).toBeUndefined();
    expect(viteConfig.preview.host).toBe("localhost");
    for (const script of Object.values(pkg.scripts)) expect(script).not.toMatch(/--host/);
  });

  it("repassa à API só /auth, /speech, /gloss, /signs, /translation, /tts, /rooms, /assistente e os .task do MediaPipe, sem prefixo e com o IP real", () => {
    expect(Object.keys(viteConfig.server.proxy).sort()).toEqual(["/assets/mediapipe", "/assistente", "/auth", "/gloss", "/rooms", "/signs", "/speech", "/translation", "/tts"]);
    for (const rule of Object.values(viteConfig.server.proxy)) {
      expect(rule.target).toBe("http://127.0.0.1:8000");
      expect(rule.xfwd).toBe(true);
    }
  });

  it("build sem source maps, sem data: e sem ler o .env da raiz", () => {
    expect(viteConfig.build.sourcemap).toBe(false);
    expect(viteConfig.build.assetsInlineLimit).toBe(0);
    expect(viteConfig.envDir).toBe("./sem-env");
    expect(viteConfig.html.cspNonce).toBe("__CSP_NONCE__");
  });
});

describe(".npmrc e package.json", () => {
  it("sem scripts de instalação, versões exatas e registro oficial", () => {
    for (const line of ["ignore-scripts=true", "save-exact=true", "engine-strict=true", "registry=https://registry.npmjs.org/"]) {
      expect(npmrc).toContain(line);
    }
    for (const version of [...Object.values(pkg.dependencies), ...Object.values(pkg.devDependencies)]) {
      expect(version).toMatch(/^\d+\.\d+\.\d+$/);
    }
    expect(pkg.scripts).not.toHaveProperty("preinstall");
    expect(pkg.scripts).not.toHaveProperty("postinstall");
  });
});

describe("check-lockfile", () => {
  it("aceita só o registro oficial com integrity sha512", () => {
    const ok = { packages: { "": {}, "node_modules/a": { resolved: "https://registry.npmjs.org/a/-/a-1.0.0.tgz", integrity: "sha512-x" } } };
    expect(lockfileProblems(ok)).toEqual([]);
    const bad = {
      packages: {
        "node_modules/git": { resolved: "git+https://github.com/x/y.git", integrity: "sha512-x" },
        "node_modules/outro": { resolved: "https://evil.example/x.tgz", integrity: "sha512-x" },
        "node_modules/sem-hash": { resolved: "https://registry.npmjs.org/z/-/z-1.0.0.tgz", integrity: "sha1-x" },
      },
    };
    expect(lockfileProblems(bad)).toHaveLength(3);
  });
});

describe("audit-check", () => {
  const audit = {
    vulnerabilities: {
      picomatch: { via: [{ url: "https://github.com/advisories/GHSA-aaaa", severity: "high", title: "ReDoS" }] },
      vite: { via: ["picomatch"] },
    },
  };
  const entry = { ghsa: "GHSA-aaaa", package: "picomatch", added: "2026-11-17", expires: "2026-12-17" };

  it("lê os alertas de origem", () => {
    expect(advisoriesOf(audit)).toEqual([{ ghsa: "GHSA-aaaa", package: "picomatch", severity: "high", title: "ReDoS" }]);
  });

  it("passa com a exceção aprovada e válida", () => {
    expect(auditProblems(audit, { entries: [entry] }, new Date("2026-12-17T12:00:00Z")).problems).toEqual([]);
  });

  it("falha com alerta fora da allowlist, exceção vencida ou validade longa", () => {
    expect(auditProblems(audit, { entries: [] }).problems).toHaveLength(1);
    expect(auditProblems(audit, { entries: [entry] }, new Date("2026-12-18T00:00:01Z")).problems[0]).toMatch(/vencida/);
    const long = { ...entry, expires: "2027-01-30" };
    expect(auditProblems(audit, { entries: [long] }, new Date("2026-11-20")).problems[0]).toMatch(/validade maior/);
  });

  it("avisa quando uma exceção não é mais necessária", () => {
    expect(auditProblems({ vulnerabilities: {} }, { entries: [entry] }, new Date("2026-11-20")).warnings).toHaveLength(1);
  });
});
