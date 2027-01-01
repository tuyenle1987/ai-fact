import { defineConfig } from "@playwright/test";
import { chmodSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

// The server under test runs in a sandbox: a tmp HOME and data dir, with the fake claude and a fake launchctl,
// so nothing reaches the real HOME, launchd or Claude. Workers load this file again; the env keeps one sandbox.
const root = resolve(import.meta.dirname, "..");
const sandbox = (process.env.AI_FACT_E2E_SANDBOX ??= mkdtempSync(join(tmpdir(), "ai-fact-e2e-")));
const home = join(sandbox, "home"),
  data = join(sandbox, "data"),
  bin = join(sandbox, "bin");
const venv = join(root, ".venv", "bin"); // `uv sync` makes it, locally and in CI
const PORT = Number(process.env.AI_FACT_E2E_PORT ?? 8797);
mkdirSync(home, { recursive: true });
mkdirSync(bin, { recursive: true });
function script(name: string, body: string): string {
  const f = join(bin, name);
  writeFileSync(f, `#!/bin/sh\n${body}\n`);
  chmodSync(f, 0o755);
  return f;
}
const claude = script("claude", `exec "${join(venv, "python")}" "${join(root, "tests", "fakes", "fake_claude.py")}" "$@"`);
script("launchctl", "exit 1"); // nothing is ever loaded
for (const k of ["AI_FACT_DB", "AI_FACT_MODEL", "AI_FACT_CONTEXT", "FAKE_CLAUDE_MODE", "FAKE_CLAUDE_STATE", "PORT"]) delete process.env[k];

export default defineConfig({
  testDir: "e2e",
  workers: 1, // one server and one sandbox
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://localhost:${PORT}`,
    channel: process.env.CI ? undefined : "chrome", // locally the installed Google Chrome; CI installs chromium
    launchOptions: { args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] }, // WebGL with no GPU
    trace: "retain-on-failure",
  },
  webServer: {
    command: `"${join(venv, "ai-fact")}" setup && "${join(venv, "ai-fact")}" serve --port ${PORT}`,
    url: `http://localhost:${PORT}/api/ping`,
    reuseExistingServer: false,
    env: {
      HOME: home,
      AI_FACT_HOME: data,
      AI_FACT_CLAUDE: claude,
      FAKE_SLEEP: "0",
      HF_HUB_OFFLINE: "1",
      PATH: `${bin}:${process.env.PATH ?? ""}`,
    },
  },
});
