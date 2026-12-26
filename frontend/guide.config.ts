import { defineConfig } from "@playwright/test";
import path from "node:path";
import base from "./playwright.config";
import { apiEnv } from "./e2e/env";

// Makes docs/Vidhi-User-Guide.pdf with pictures of the real application: npm run guide
// The API reads court dates from a file of invented data, so no paid service is called.
export const courtFile = path.join(apiEnv.VIDHI_STORAGE_DIR, "..", "court.json");
const [api, web] = base.webServer as { command: string; env: Record<string, string> }[];
api.env = {
  ...api.env,
  VIDHI_COURT_SOURCE: "file",
  VIDHI_COURT_SOURCE_NAME: "Sample court source",
  VIDHI_COURT_SOURCE_PATH: courtFile,
  VIDHI_COURT_SOURCE_TERMS_REVIEWED_ON: "2026-12-26",
};

export default defineConfig({ ...base, testDir: "guide", timeout: 180_000, webServer: [api, web] as typeof base.webServer });
