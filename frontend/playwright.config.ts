import { defineConfig } from "@playwright/test";
import { API, WEB, apiEnv, python } from "./e2e/env";

// Starts its own API (SQLite in a temporary folder, no AI provider) and web server on spare ports.
export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  workers: 1, // the tests share one server
  use: {
    baseURL: WEB,
    channel: process.env.CI ? "chromium" : "chrome", // the full browser: the smaller headless one cannot show a PDF
    locale: "en-IN",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: `${python} -m uvicorn app.main:app --port ${new URL(API).port} --no-access-log`,
      cwd: "../backend",
      url: `${API}/ready`,
      env: apiEnv,
    },
    {
      // VIDHI_E2E_BUILT=1 reuses the last build, when only the tests changed.
      command: `${process.env.VIDHI_E2E_BUILT ? "" : "npx next build && "}npx next start -p ${new URL(WEB).port}`,
      url: `${WEB}/login`,
      timeout: 180_000,
      env: { VIDHI_E2E: "1", NEXT_PUBLIC_API_URL: `${API}/api`, NEXT_TELEMETRY_DISABLED: "1" },
    },
  ],
});
