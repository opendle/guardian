// Background media (tabs that play but are not the active tab of the focused window) and Chrome app windows.
import type { Worker } from "@playwright/test";
import { restriction, expect, test, waitGuard } from "./harness";

type MediaTab = { tab_id: number; window_id: number; subject: { url: string } };
type StateMsg = { type: "state"; tab: { subject: { url: string } } | null; media_tabs?: MediaTab[] };

const lastState = (app: { of(t: string): unknown[] }) => app.of("state").at(-1) as StateMsg | undefined;
const mediaUrls = (app: { of(t: string): unknown[] }) => lastState(app)?.media_tabs?.map((m) => m.subject.url) ?? [];

/** Opens and focuses a second window: the first window keeps playing, visible but unfocused. */
async function focusNewWindow(sw: Worker, url: string): Promise<void> {
  await sw.evaluate(async (u) => void (await chrome.windows.create({ url: u, focused: true })), url);
}

test("media in an unfocused window: reported, checked again on recheck, paused on challenge", async ({
  app,
  context,
  sw,
  origin,
}) => {
  const bg = await context.newPage();
  await bg.goto(origin("music.test") + "/tune?media=1");
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://music.test/tune?media=1");

  await focusNewWindow(sw, origin("docs.test") + "/essay");
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://docs.test/essay");
  await expect.poll(() => mediaUrls(app)).toEqual(["http://music.test/tune?media=1"]);

  // TTL expiry: the Mac app sends recheck for the media tab; the decision is now challenge.
  const before = app.of("check").filter((m) => JSON.stringify(m).includes("music.test")).length;
  app.override = (url) => (url.includes("music.test") ? { verdict: "challenge", reason: "Enough music." } : undefined);
  app.push({ type: "recheck", subject_keys: ["web:http://music.test/tune?media=1"] });
  await expect
    .poll(() => app.of("check").filter((m) => JSON.stringify(m).includes("music.test")).length)
    .toBe(before + 1);
  await waitGuard(bg, true);
  await expect.poll(() => bg.evaluate(() => (document.getElementById("a") as HTMLAudioElement).paused)).toBe(true);
  await expect.poll(() => mediaUrls(app)).toEqual([]);
  // The focused tab keeps its own state and gets no overlay.
  expect(lastState(app)?.tab?.subject.url).toBe("http://docs.test/essay");
});

test("autoplay in an unfocused window: the next subject is checked and blocked", async ({
  app,
  context,
  sw,
  origin,
}) => {
  const bg = await context.newPage();
  await bg.goto(origin("videos.test") + "/first?media=1");
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://videos.test/first?media=1");
  await focusNewWindow(sw, origin("docs.test") + "/essay");
  await expect.poll(() => mediaUrls(app)).toEqual(["http://videos.test/first?media=1"]);

  // As YouTube autoplay: SPA navigation to the next video while the media keeps playing.
  await bg.evaluate(() => history.pushState({}, "", "/block-next?media=1"));
  await app.waitFor("check", (m) => JSON.stringify(m).includes("videos.test/block-next"));
  await restriction(bg);
  await expect.poll(() => mediaUrls(app)).toEqual([]);
});

test.describe("Chrome app window (installed web app)", () => {
  test.use({ appWindowPath: "/block-app" });

  test("is tracked and enforced like a normal window", async ({ app, sw }) => {
    await app.waitFor("check", (m) => JSON.stringify(m).includes("pwa.test/block-app"));
    await expect
      .poll(async () =>
        sw.evaluate(async () => {
          const wins = await chrome.windows.getAll({ populate: true, windowTypes: ["app"] });
          const tabId = wins[0]?.tabs?.[0]?.id;
          if (tabId === undefined) return false;
          const [result] = await chrome.scripting.executeScript({
            target: { tabId },
            func: () => !!document.querySelector("pc-guard"),
          });
          return result?.result;
        }),
      )
      .toBe(true);
  });
});
