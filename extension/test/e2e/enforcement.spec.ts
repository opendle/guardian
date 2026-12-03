import { expect, hasGuard, test, waitGuard, EXTENSION_ID } from "./harness";

test("hello uses the token, the fixed origin and protocol 1", async ({ app, sw }) => {
  expect(sw.url()).toContain(EXTENSION_ID);
  const hello = await app.waitFor("hello");
  expect(app.origins[0]).toBe(`chrome-extension://${EXTENSION_ID}`);
  expect(hello).toMatchObject({ token: app.token, protocol: 1, extension_version: "1.0.0" });
  expect(hello.instance_id).toMatch(/^[0-9a-f-]{36}$/);
  expect(hello.chrome_version).toMatch(/^\d+\./);
});

test("allow: check carries page metadata, no overlay", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("www.example.test") + "/home?utm_source=x&a=1#top");
  const check = await app.waitFor("check", (m) => JSON.stringify(m).includes("example.test"));
  expect(check.subject).toEqual({
    kind: "web",
    url: "http://www.example.test/home?a=1",
    title: "Home page",
    description: "Description of home.",
    meta: { site: null, lang: "en", og_site_name: "Test Site" },
  });
  await page.waitForTimeout(800);
  expect(await hasGuard(page)).toBe(false);
});

test("YouTube: waits for the channel and sends video metadata", async ({ app, context }) => {
  const page = await context.newPage();
  await page.goto("https://www.youtube.com/watch?v=hFZFjoX2cGg&t=1s");
  const check = await app.waitFor("check", (m) => JSON.stringify(m).includes("hFZFjoX2cGg"));
  expect(check.subject).toMatchObject({
    url: "https://www.youtube.com/watch?v=hFZFjoX2cGg",
    meta: {
      site: "youtube",
      page: "watch",
      video_id: "hFZFjoX2cGg",
      channel_id: "UCY1kMZp36IQSyNx_9h4mpCg",
      channel_name: "Mark Rober",
      duration_seconds: 1220,
      is_short: false,
    },
  });
});

test("SPA navigation sends a new check", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("spa.test") + "/home");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("spa.test/home"));
  await page.click("#spa");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("spa.test/spa-"));
});

test("challenge: overlay pauses media, Go back sends the choice and leaves", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("start.test") + "/home");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("start.test"));
  await page.goto(origin("video.test") + "/challenge?media=1");
  await waitGuard(page, true);
  await expect.poll(() => page.evaluate(() => (document.getElementById("a") as HTMLAudioElement).paused)).toBe(true);
  // Page input is blocked while the overlay shows.
  await page.keyboard.press("Enter");
  const resp = await app.waitFor("challenge_response");
  expect(resp).toMatchObject({ choice: "go_back", check_id: expect.stringMatching(/^check-/) });
  await expect(page).toHaveURL(/start\.test\/home/);
  await waitGuard(page, false);
});

test("challenge: Continue removes the overlay and resumes media", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("video.test") + "/challenge?media=1");
  await waitGuard(page, true);
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Enter");
  const resp = await app.waitFor("challenge_response");
  expect(resp.choice).toBe("continue");
  await waitGuard(page, false);
  await expect.poll(() => page.evaluate(() => (document.getElementById("a") as HTMLAudioElement).paused)).toBe(false);
  // Same decision again (same check): no new challenge.
  app.push({ type: "recheck", all: true });
  await page.waitForTimeout(800);
  expect(await hasGuard(page)).toBe(false);
});

test("overlay comes back when a page script removes it", async ({ context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("video.test") + "/challenge");
  await waitGuard(page, true);
  await page.evaluate(() => document.querySelector("pc-guard")?.remove());
  await waitGuard(page, true, 2000);
  await page.evaluate(() => {
    const g = document.querySelector("pc-guard") as HTMLElement;
    g.style.setProperty("display", "none", "important");
  });
  await expect
    .poll(() => page.evaluate(() => getComputedStyle(document.querySelector("pc-guard")!).display))
    .toBe("block");
});

test("pending: overlay shows while the decision is slow, then clears", async ({ context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("slow.test") + "/slow");
  await waitGuard(page, true, 1400);
  await waitGuard(page, false, 5000);
});

test("block: block page, Ask a parent, live status, approve returns to the page", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("start.test") + "/home");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("start.test"));
  const target = origin("www.roblox.test") + "/block/games";
  await page.goto(target);
  await expect(page).toHaveURL(new RegExp(`^chrome-extension://${EXTENSION_ID}/blocked.html#`));
  await expect(page.getByRole("heading", { name: "This page is blocked" })).toBeVisible();
  await expect(page.getByText("Games are blocked until 18:00.")).toBeVisible();

  await page.getByRole("button", { name: "Ask a parent" }).click();
  await page.getByPlaceholder("Add a message").fill("Can I play with Tom for 30 min?");
  await page.getByRole("button", { name: "Send" }).click();
  const req = await app.waitFor("access_request");
  expect(req).toMatchObject({
    message: "Can I play with Tom for 30 min?",
    check_id: expect.stringMatching(/^check-/),
    subject: { url: "http://www.roblox.test/block/games" },
  });
  await expect(page.getByText("Waiting for a parent")).toBeVisible();

  // Reload keeps the request status.
  await page.reload();
  await expect(page.getByText("Waiting for a parent")).toBeVisible();

  app.granted.add("http://www.roblox.test/block/games");
  app.override = (url) => (app.granted.has(url) ? { verdict: "allow" } : undefined);
  app.push({ type: "request_resolved", request_id: app.requestIds.at(-1)!, status: "approved" });
  await expect(page).toHaveURL(target, { timeout: 5000 });
  // "Go back" history stays clean: the block page replaced the blocked entry.
  await page.goBack();
  await expect(page).toHaveURL(/start\.test\/home/);
});

test("block: Go back returns to the previous page", async ({ context, origin, app }) => {
  const page = await context.newPage();
  await page.goto(origin("start.test") + "/home");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("start.test"));
  await page.goto(origin("www.roblox.test") + "/block");
  await expect(page.getByRole("heading", { name: "This page is blocked" })).toBeVisible();
  await page.getByRole("button", { name: "Go back" }).click();
  await expect(page).toHaveURL(/start\.test\/home/);
});

test("block: a denied request shows the answer", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("www.roblox.test") + "/block");
  await page.getByRole("button", { name: "Ask a parent" }).click();
  await page.getByRole("button", { name: "Send" }).click();
  await app.waitFor("access_request");
  await expect(page.getByText("Waiting for a parent")).toBeVisible();
  app.push({ type: "request_resolved", request_id: app.requestIds.at(-1)!, status: "denied" });
  await expect(page.getByText("A parent said no")).toBeVisible();
});

test("block: a retry after a failed send reuses the request ID", async ({ app, context, origin }) => {
  app.failAccessRequests = 1;
  const page = await context.newPage();
  await page.goto(origin("www.roblox.test") + "/block");
  await page.getByRole("button", { name: "Ask a parent" }).click();
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Could not send")).toBeVisible();
  await page.getByRole("button", { name: "Ask again" }).click();
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Waiting for a parent")).toBeVisible();
  const reqs = app.of("access_request");
  expect(reqs).toHaveLength(2);
  expect(reqs[0]?.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
  expect(reqs[1]?.request_id).toBe(reqs[0]?.request_id);
  expect(reqs[1]?.id).not.toBe(reqs[0]?.id);
});
