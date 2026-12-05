import { chromium } from "@playwright/test";
import { cpSync, mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, waitGuard } from "./harness";

const ROOT = join(import.meta.dirname, "../..");

test("fail-closed: overlay on web tabs while the Mac app is away, removed when it is back", async ({
  app,
  context,
  origin,
}) => {
  test.setTimeout(60_000);
  const page = await context.newPage();
  await page.goto(origin("a.test") + "/home");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("a.test"));

  await app.stop();
  await page.waitForTimeout(12_000);
  expect(await page.evaluate(() => !!document.querySelector("pc-guard"))).toBe(false);
  await waitGuard(page, true, 8_000);

  // New tabs are covered at once.
  const other = await context.newPage();
  await other.goto(origin("b.test") + "/new");
  await waitGuard(other, true, 3_000);

  const before = app.of("hello").length;
  await app.start();
  await expect.poll(() => app.of("hello").length, { timeout: 15_000 }).toBeGreaterThan(before);
  await waitGuard(other, false, 5_000);
  await page.bringToFront();
  await waitGuard(page, false, 5_000);
});

test("fail-closed: wrong token never unlocks", async ({ app, context, origin }) => {
  test.setTimeout(60_000);
  app.token = "another-token";
  const page = await context.newPage();
  await page.goto(origin("a.test") + "/home");
  await waitGuard(page, true, 20_000);
  expect(app.of("check")).toHaveLength(0);
});

test("unmanaged install (no config.json, no policy) stays idle past the offline window", async () => {
  test.setTimeout(45_000);
  const tmp = mkdtempSync(join(tmpdir(), "pc-ext-unmanaged-"));
  const ext = join(tmp, "extension");
  cpSync(join(ROOT, "dist"), ext, { recursive: true });
  const server = createServer((_req, res) => {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end("<!doctype html><html><head><title>Test</title></head><body><h1>Open</h1></body></html>");
  });
  const port = await new Promise<number>((r) =>
    server.listen(0, "127.0.0.1", () => r((server.address() as AddressInfo).port)),
  );
  const context = await chromium.launchPersistentContext(join(tmp, "profile"), {
    channel: "chromium",
    headless: true,
    args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`],
  });
  try {
    const sw = context.serviceWorkers()[0] ?? (await context.waitForEvent("serviceworker"));
    const page = await context.newPage();
    await page.goto(`http://127.0.0.1:${port}/`);
    await page.waitForTimeout(17_000);
    expect(await page.evaluate(() => !!document.querySelector("pc-guard"))).toBe(false);
    const alarms = await sw.evaluate(() => chrome.alarms.getAll());
    expect(alarms).toHaveLength(0);
  } finally {
    await context.close();
    server.close();
    rmSync(tmp, { recursive: true, force: true });
  }
});
