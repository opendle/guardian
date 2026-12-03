import { defineConfig, devices } from "@playwright/test"
import { resolve } from "node:path"

export const PORT = Number(process.env.E2E_PORT ?? 8799)
export const BASE = `http://localhost:${PORT}`
export const DATA = resolve("test-results/.e2e-data")
export const AUTH = resolve("test-results/.auth.json")

const browser = { ...devices["Desktop Chrome"], timezoneId: "Europe/Paris", storageState: AUTH }

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  timeout: 30_000,
  expect: { timeout: 8_000 },
  use: { baseURL: BASE, trace: "retain-on-failure" },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/, use: { ...devices["Desktop Chrome"] } },
    {
      name: "e2e",
      testMatch: /\.spec\.ts/,
      testIgnore: /screens\.spec\.ts/,
      dependencies: ["setup"],
      use: browser,
    },
    { name: "screens", testMatch: /screens\.spec\.ts/, dependencies: ["setup"], use: { storageState: AUTH } },
  ],
  webServer: {
    command: "sh e2e/server.sh",
    url: `${BASE}/healthz`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: { E2E_PORT: String(PORT), E2E_DATA: DATA },
    stdout: "ignore",
    stderr: "pipe",
  },
})
