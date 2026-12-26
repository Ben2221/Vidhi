import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

// Starts its own API (SQLite in a temporary folder, no AI provider) and web server on spare ports.
const API = "http://localhost:8011";
const WEB = "http://localhost:3011";
const data = (process.env.VIDHI_E2E_DATA ??= mkdtempSync(path.join(tmpdir(), "vidhi-e2e-"))).replaceAll("\\", "/");
const python = process.env.VIDHI_PYTHON ?? (process.platform === "win32" ? ".venv\\Scripts\\python.exe" : "python");

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  workers: 1, // the tests share one server
  use: {
    baseURL: WEB,
    channel: process.env.CI ? undefined : "chrome",
    locale: "en-IN",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: `${python} -m uvicorn app.main:app --port 8011 --no-access-log`,
      cwd: "../backend",
      url: `${API}/ready`,
      env: {
        VIDHI_ENV: "test",
        VIDHI_DATABASE_URL: `sqlite:///${data}/e2e.db`,
        VIDHI_STORAGE_DIR: `${data}/objects`,
        VIDHI_JWT_SECRET: "browser-tests-only-0000000000000000000000",
        VIDHI_LLM_PROVIDER: "offline",
        VIDHI_CORS_ORIGINS: WEB,
        VIDHI_PUBLIC_WEB_URL: WEB,
      },
    },
    {
      command: "npx next build && npx next start -p 3011",
      url: `${WEB}/login`,
      timeout: 180_000,
      env: { VIDHI_E2E: "1", NEXT_PUBLIC_API_URL: `${API}/api`, NEXT_TELEMETRY_DISABLED: "1" },
    },
  ],
});
