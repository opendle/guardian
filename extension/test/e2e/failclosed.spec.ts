import { expect, test, waitGuard } from "./harness";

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
