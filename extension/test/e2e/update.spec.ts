import { expect, test, waitGuard } from "./harness";

test("newer version in hello_ack reloads once, then content scripts come back in open tabs", async ({
  app,
  context,
  origin,
}) => {
  const page = await context.newPage();
  await page.goto(origin("video.test") + "/challenge");
  await waitGuard(page, true);

  app.shipVersion = "1.0.1";
  await app.stop();
  await app.start();
  // Reload → second hello from the reloaded extension, still 1.0.0 on disk → no loop.
  await expect.poll(() => app.of("hello").length, { timeout: 20_000 }).toBeGreaterThanOrEqual(3);
  await page.waitForTimeout(3000);
  expect(app.of("hello").length).toBe(3);

  // The re-injected content script still enforces in the open tab.
  await page.bringToFront();
  app.push({ type: "recheck", all: true });
  await waitGuard(page, true);
  const before = app.of("challenge_response").length;
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Enter");
  await expect.poll(() => app.of("challenge_response").length).toBe(before + 1);
  await waitGuard(page, false);
});

test("reload message reloads the extension", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("a.test") + "/home");
  await app.waitFor("check");
  app.push({ type: "reload", extension_version: "1.0.0" });
  await expect.poll(() => app.of("hello").length, { timeout: 15_000 }).toBe(2);
});
