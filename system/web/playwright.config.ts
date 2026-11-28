import { defineConfig, devices } from "@playwright/test";

import { EN_COOKIE } from "./e2e/lang";
import { CONFIRMATIONS_STORE, DATA_DIR } from "./e2e/paths";

// E2E runs a real agent API (against TEST_DATABASE_URL) and the Next dev server on
// dedicated ports, so it never collides with `make dev`.
const AGENT_PORT = 8010;
const WEB_PORT = 3010;
export const E2E_TOKEN = "e2e-internal-token";


const databaseUrl = process.env.TEST_DATABASE_URL;
// Synthetic analytics store (make seed-synthetic). Never point E2E at real data.
// E2E_DATA_DIR: another synthetic folder (make bench-web: the real-scale package).
const dataDir = DATA_DIR;
// E2E_SCOPING=1: a second pass with the v2 role model and planner scoping on (e2e/scoping.spec.ts
// only); the default pass runs every other spec with the defaults (legacy, scoping off).
const scoping = process.env.E2E_SCOPING === "1";
const SCOPING_SPEC = "scoping.spec.ts";
if (!databaseUrl) {
  throw new Error("TEST_DATABASE_URL must be set (run via `make test-e2e`)");
}

export default defineConfig({
  testDir: "./e2e",
  ...(scoping ? { testMatch: SCOPING_SPEC } : { testIgnore: SCOPING_SPEC }),
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  globalSetup: "./e2e/global-setup.ts",
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "retain-on-failure",
    // most specs assert the English UI; e2e/i18n.spec.ts starts without the cookie (Italian default)
    storageState: { cookies: [EN_COOKIE], origins: [] },
    viewport: { width: 1440, height: 900 },
  },
  expect: { timeout: 10_000 },
  timeout: 60_000,
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      command: `uv run --project ../agent uvicorn innova_agent.api.main:app --port ${AGENT_PORT}`,
      url: `http://localhost:${AGENT_PORT}/health`,
      env: {
        DATABASE_URL: databaseUrl,
        DATA_DIR: dataDir,
        MACHINE: "laptop", // e2e data is synthetic: it must open under the real-data lock
        INTERNAL_API_TOKEN: E2E_TOKEN,
        OLLAMA_URL: "http://127.0.0.1:9",
        LOG_LEVEL: "WARNING",
        ROLE_MODEL: scoping ? "v2" : "legacy",
        PLANNER_SCOPING: scoping ? "on" : "off",
        // the Makefile exports the developer's .env: pin the demo switches the specs assume off
        SHOW_EMAIL_TEXT: "false",
        DEMO_REAL_DATA: "false",
        // stock on, as in the app (the engine default): pinned, not taken from the .env
        STOCK_MODE: "on",
        // ... and the cloud agents: the specs use the fake provider, never a cloud LLM
        AGENT_INTAKE_PROVIDER: "",
        AGENT_ANALYSIS_PROVIDER: "",
        AGENT_EMAIL_PROVIDER: "",
        CLOUD_LLM_AGENTS: "",
        CLOUD_LLM_CONSENT: "",
        ANTHROPIC_API_KEY: "",
        // connections stay off: no key and no export folder, so nothing is saved or connected
        CONNECTIONS_KEY: "",
        ERP_EXPORT_ROOT: "",
        // the synthetic confirmations store global-setup seeds (the API opens it per request)
        CONFIRMATIONS_STORE: CONFIRMATIONS_STORE,
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `pnpm exec next dev --port ${WEB_PORT}`,
      url: `http://localhost:${WEB_PORT}/login`,
      env: {
        AGENT_API_URL: `http://localhost:${AGENT_PORT}`,
        INTERNAL_API_TOKEN: E2E_TOKEN,
        AUTH_SECRET: "e2e-auth-secret-not-for-production-use-0000",
        AUTH_TRUST_HOST: "true",
      },
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
