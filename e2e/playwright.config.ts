import { defineConfig } from "@playwright/test"

// run.sh starts the stack and sets E2E_* (see README in AGENTS.md > e2e).
export default defineConfig({
  testDir: "tests",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  timeout: 240_000,
  expect: { timeout: 15_000 },
  outputDir: "test-results",
  use: { trace: "retain-on-failure" },
})
