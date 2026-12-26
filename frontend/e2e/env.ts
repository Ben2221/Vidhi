import { execFileSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

// VIDHI_E2E_PART (1, 2, ...) gives a run its own ports and build folder, so that parts of the suite can run side by side.
const part = Number(process.env.VIDHI_E2E_PART ?? 0);
export const API = `http://localhost:${8011 + part}`;
export const WEB = `http://localhost:${3011 + part}`;
export const PLATFORM_ADMIN = "corpus@vidhi-e2e.in";
// Playwright loads this file in more than one process; the environment variable keeps them on one folder.
const data = (process.env.VIDHI_E2E_DATA ??= mkdtempSync(path.join(tmpdir(), "vidhi-e2e-"))).replaceAll("\\", "/");
export const python = process.env.VIDHI_PYTHON ?? (process.platform === "win32" ? ".venv\\Scripts\\python.exe" : "python");

export const apiEnv = {
  VIDHI_ENV: "test",
  VIDHI_DATABASE_URL: `sqlite:///${data}/e2e.db`,
  VIDHI_STORAGE_DIR: `${data}/objects`,
  VIDHI_JWT_SECRET: "browser-tests-only-0000000000000000000000",
  VIDHI_LLM_PROVIDER: "offline",
  VIDHI_COURT_SOURCE: "off", // never the paid source of a developer's own .env
  VIDHI_CORS_ORIGINS: WEB,
  VIDHI_PUBLIC_WEB_URL: WEB,
  VIDHI_PLATFORM_ADMINS: PLATFORM_ADMIN,
  VIDHI_SIGNUPS_PER_HOUR: "100", // every test registers its own firm from one address
};

/** What an operator does on the server. */
export function grantPlatformAdmin(email: string) {
  execFileSync(python.includes("/") || python.includes("\\") ? path.resolve("../backend", python) : python, ["-m", "app.platform_admin", "grant", email, "--yes"], { cwd: "../backend", env: { ...process.env, ...apiEnv } });
}
