import { expect, restriction, hasGuard, test, waitGuard, EXTENSION_ID } from "./harness";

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
  await restriction(page);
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
  await restriction(page);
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
  await restriction(page);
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

test("pending: a slow check stays silent", async ({ context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("slow.test") + "/slow");
  await page.waitForTimeout(1000);
  expect(await hasGuard(page)).toBe(false);
});

test("block: block page, Ask a parent, live status, approve returns to the page", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("start.test") + "/home");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("start.test"));
  const target = origin("www.roblox.test") + "/block/games";
  await page.goto(target);
  let guard = await restriction(page);
  await expect(guard.getByRole("heading", { name: "This page is blocked" })).toBeVisible();
  await expect(guard.getByText("Games are blocked until 18:00.")).toBeVisible();

  await guard.getByRole("button", { name: "Ask a parent" }).click();
  await guard.getByPlaceholder("Add a message").fill("Can I play with Tom for 30 min?");
  await guard.getByRole("button", { name: "Send" }).click();
  const req = await app.waitFor("access_request");
  expect(req).toMatchObject({
    message: "Can I play with Tom for 30 min?",
    check_id: expect.stringMatching(/^check-/),
    subject: { url: "http://www.roblox.test/block/games" },
  });
  await expect(guard.getByText("Waiting for a parent")).toBeVisible();

  // Reload keeps the request status.
  await page.reload();
  guard = await restriction(page);
  await expect(guard.getByText("Waiting for a parent")).toBeVisible();

  app.granted.add("http://www.roblox.test/block/games");
  app.push({ type: "request_resolved", request_id: app.requestIds.at(-1)!, status: "approved" });
  await expect(page).toHaveURL(target, { timeout: 5000 });
  await waitGuard(page, false);
  await page.goBack();
  await expect(page).toHaveURL(/start\.test\/home/);
});

test("block: Go back returns to the previous page", async ({ context, origin, app }) => {
  const page = await context.newPage();
  await page.goto(origin("start.test") + "/home");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("start.test"));
  await page.goto(origin("www.roblox.test") + "/block");
  const guard = await restriction(page);
  await expect(guard.getByRole("heading", { name: "This page is blocked" })).toBeVisible();
  await guard.getByRole("button", { name: "Go back" }).click();
  await expect(page).toHaveURL(/start\.test\/home/);
});

test("block: a denied request shows the answer", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("www.roblox.test") + "/block");
  const guard = await restriction(page);
  await guard.getByRole("button", { name: "Ask a parent" }).click();
  await guard.getByRole("button", { name: "Send" }).click();
  await app.waitFor("access_request");
  await expect(guard.getByText("Waiting for a parent")).toBeVisible();
  app.push({ type: "request_resolved", request_id: app.requestIds.at(-1)!, status: "denied" });
  await expect(guard.getByText("A parent said no")).toBeVisible();
  app.override = () => ({ verdict: "block", checkId: "new-check", reason: "Only school sites are available." });
  app.push({ type: "recheck", all: true });
  await expect.poll(() => page.frames().some((f) => f.url().includes("blocked.html#") && f !== guard)).toBe(true);
  const updated = await restriction(page);
  await expect(updated.getByText("Only school sites are available.")).toBeVisible();
  await expect(updated.getByRole("button", { name: "Ask a parent" })).toBeVisible();
});

test("block: a retry after a failed send reuses the request ID", async ({ app, context, origin }) => {
  app.failAccessRequests = 1;
  const page = await context.newPage();
  await page.goto(origin("www.roblox.test") + "/block");
  const guard = await restriction(page);
  await guard.getByRole("button", { name: "Ask a parent" }).click();
  await guard.getByRole("button", { name: "Send" }).click();
  await expect(guard.getByText("Could not send")).toBeVisible();
  await guard.getByRole("button", { name: "Ask again" }).click();
  await guard.getByRole("button", { name: "Send" }).click();
  await expect(guard.getByText("Waiting for a parent")).toBeVisible();
  const reqs = app.of("access_request");
  expect(reqs).toHaveLength(2);
  expect(reqs[0]?.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
  expect(reqs[1]?.request_id).toBe(reqs[0]?.request_id);
  expect(reqs[1]?.id).not.toBe(reqs[0]?.id);
});

test("a full unlock keeps form data in all blocked tabs", async ({ app, context, origin }) => {
  const pages = [];
  for (const path of ["/block", "/challenge"]) {
    const page = await context.newPage();
    await page.goto(origin("study.test") + path);
    await restriction(page);
    await page.evaluate(() => {
      const input = document.createElement("input");
      input.value = "My homework";
      document.body.append(input);
    });
    pages.push(page);
  }
  app.override = () => ({ verdict: "allow" });
  app.push({ type: "recheck", all: true });
  for (const page of pages) {
    await waitGuard(page, false);
    await expect(page.locator("input")).toHaveValue("My homework");
  }
});

test("a challenge can go to a parent with its original check", async ({ app, context, origin }) => {
  const page = await context.newPage();
  await page.goto(origin("study.test") + "/challenge");
  const guard = await restriction(page);
  await guard.getByRole("button", { name: "Ask a parent" }).click();
  await guard.getByRole("button", { name: "Send" }).click();
  const req = await app.waitFor("access_request");
  expect(req.check_id).toMatch(/^check-/);
  expect(app.of("challenge_response")).toHaveLength(0);
  await expect(guard.getByRole("status")).toHaveText("Waiting for a parent");
});

test("an automatic request keeps its reason and resumes the blocked media after approval", async ({
  app,
  context,
  origin,
}) => {
  const page = await context.newPage();
  const url = origin("study.test") + "/lesson?media=1";
  const reason = "This video shows a dangerous stunt.";
  app.override = (u) =>
    u === url ? { verdict: "block", source: "llm", reason, requestId: "req-auto", delayMs: 300 } : undefined;
  await page.goto(url);
  const guard = await restriction(page);
  await expect(guard.getByText(reason)).toBeVisible();
  await expect(guard.getByRole("status")).toHaveText("Waiting for a parent");
  await expect(page.locator("audio")).toHaveJSProperty("paused", true);
  expect(app.of("access_request")).toHaveLength(0);
  app.override = null;
  app.push({ type: "request_resolved", request_id: "req-auto", status: "approved" });
  await waitGuard(page, false);
  await expect(page.locator("audio")).toHaveJSProperty("paused", false);
});

test("an AI approval with a reason leaves the page clear", async ({ app, context, origin }) => {
  app.override = () => ({ verdict: "allow", source: "llm", reason: "This is a science lesson." });
  const page = await context.newPage();
  await page.goto(origin("study.test") + "/lesson");
  await app.waitFor("check", (m) => JSON.stringify(m).includes("study.test"));
  await page.waitForTimeout(500);
  expect(await hasGuard(page)).toBe(false);
  await expect(page.locator("pc-notice")).toHaveCount(0);
});
