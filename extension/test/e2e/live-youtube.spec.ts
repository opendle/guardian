// Real YouTube (network): metadata after SPA navigation, challenge over the player.
// Run when YouTube changes its pages: `make e2e-live`.
import { chromium, type Page } from "@playwright/test";
import { cpSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, FakeApp } from "./harness";
import { test as base } from "@playwright/test";

const test = base;
test.skip(!process.env.LIVE, "set LIVE=1 (make e2e-live)");

async function freePort(): Promise<number> {
  const s = createServer();
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", () => r()));
  const port = (s.address() as { port: number }).port;
  await new Promise((r) => s.close(r));
  return port;
}

async function withBrowser(app: FakeApp, fn: (page: Page) => Promise<void>): Promise<void> {
  const tmp = mkdtempSync(join(tmpdir(), "pc-ext-live-"));
  const ext = join(tmp, "extension");
  cpSync(join(import.meta.dirname, "../../dist"), ext, { recursive: true });
  writeFileSync(join(ext, "config.json"), JSON.stringify({ port: app.port, token: app.token }));
  const context = await chromium.launchPersistentContext(join(tmp, "profile"), {
    channel: "chromium",
    headless: true,
    locale: "en-US",
    viewport: { width: 1280, height: 800 },
    args: [
      `--disable-extensions-except=${ext}`,
      `--load-extension=${ext}`,
      "--autoplay-policy=no-user-gesture-required",
    ],
  });
  try {
    await fn(await context.newPage());
  } finally {
    await context.close();
    rmSync(tmp, { recursive: true, force: true });
  }
}

type Check = { subject: { url: string; title: string; meta: Record<string, unknown> } };
const lastCheck = (app: FakeApp, part: string) =>
  (app.of("check") as unknown as Check[]).filter((c) => c.subject.url.includes(part)).at(-1);

test("YouTube metadata on first load and after SPA navigation", async () => {
  test.setTimeout(120_000);
  const app = new FakeApp(await freePort(), "live");
  await app.start();
  await withBrowser(app, async (page) => {
    await page.goto("https://www.youtube.com/watch?v=hFZFjoX2cGg");
    await expect.poll(() => lastCheck(app, "hFZFjoX2cGg")?.subject.meta.channel_id).toBe("UCY1kMZp36IQSyNx_9h4mpCg");

    const next = await page.evaluate(() => {
      const a = Array.from(document.querySelectorAll<HTMLAnchorElement>("a[href^='/watch?v=']")).find(
        (x) => !x.href.includes("hFZFjoX2cGg"),
      );
      a?.click();
      return new URL(a!.href).searchParams.get("v")!;
    });
    await expect.poll(() => lastCheck(app, next)?.subject.meta.channel_id, { timeout: 15_000 }).toMatch(/^UC/);
    const c = lastCheck(app, next)!;
    console.log(JSON.stringify(c.subject));
    expect(c.subject.title).not.toContain("Backyard Squirrel Maze 1.0");

    await page.goto("https://www.youtube.com/@MarkRober");
    await expect.poll(() => lastCheck(app, "@MarkRober")?.subject.meta.channel_id).toBe("UCY1kMZp36IQSyNx_9h4mpCg");
  });
  await app.stop();
});

test("challenge pauses the YouTube player and blocks its shortcuts", async () => {
  test.setTimeout(120_000);
  const app = new FakeApp(await freePort(), "live");
  app.override = (url) =>
    url.includes("/watch") ? { verdict: "challenge", reason: "That is a lot of YouTube today." } : undefined;
  await app.start();
  await withBrowser(app, async (page) => {
    await page.goto("https://www.youtube.com/watch?v=hFZFjoX2cGg");
    await expect.poll(() => page.evaluate(() => !!document.querySelector("pc-guard"))).toBe(true);
    await page.waitForTimeout(3000);
    await page.keyboard.press("k");
    await page.keyboard.press("Space");
    await page.waitForTimeout(1000);
    expect(await page.evaluate(() => document.querySelector("video")?.paused)).toBe(true);
  });
  await app.stop();
});
