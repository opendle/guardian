import { expect, test } from "./harness";

type StateMsg = {
  type: "state";
  window_focused: boolean;
  tab: { tab_id: number; window_id: number; media_playing: boolean; subject: { url: string } } | null;
};

function lastState(app: { of(t: string): unknown[] }): StateMsg | undefined {
  return app.of("state").at(-1) as StateMsg | undefined;
}

test("state follows the active tab and media playback", async ({ app, context, origin }) => {
  const a = await context.newPage();
  await a.goto(origin("a.test") + "/first");
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://a.test/first");

  const b = await context.newPage();
  await b.goto(origin("b.test") + "/second?media=1");
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://b.test/second?media=1");
  await expect.poll(() => lastState(app)?.tab?.media_playing).toBe(true);

  await a.bringToFront();
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://a.test/first");
  expect(lastState(app)?.tab?.media_playing).toBe(false);
  // A tab switch is a new check (the decision may have changed).
  await expect.poll(() => app.of("check").filter((m) => JSON.stringify(m).includes("a.test/first")).length).toBe(2);

  await b.evaluate(() => (document.getElementById("a") as HTMLAudioElement).pause());
  await b.bringToFront();
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://b.test/second?media=1");
  await expect.poll(() => lastState(app)?.tab?.media_playing).toBe(false);
});

test("state follows the focused window and reports no tab when Chrome loses focus", async ({
  app,
  context,
  sw,
  origin,
}) => {
  const a = await context.newPage();
  await a.goto(origin("a.test") + "/first");
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://a.test/first");

  const win = await sw.evaluate(
    async (url) => {
      const w = await chrome.windows.create({ url, focused: true });
      return w?.id;
    },
    origin("w.test") + "/other",
  );
  await expect.poll(() => lastState(app)?.tab?.subject.url).toBe("http://w.test/other");
  expect(lastState(app)?.tab?.window_id).toBe(win);

  await sw.evaluate(async () => {
    for (const w of await chrome.windows.getAll()) await chrome.windows.update(w.id!, { focused: false });
  });
  const focusLost = await expect
    .poll(() => lastState(app)?.window_focused, { timeout: 3000 })
    .toBe(false)
    .then(() => true)
    .catch(() => false);
  if (focusLost) expect(lastState(app)?.tab).toBeNull();
  else test.info().annotations.push({ type: "note", description: "headless Chromium keeps window focus" });
});

test("heartbeat reports window focus", async ({ app, context, origin }) => {
  test.setTimeout(30_000);
  const a = await context.newPage();
  await a.goto(origin("a.test") + "/first");
  const hb = await app.waitFor("heartbeat", () => true, 15_000);
  expect(hb).toEqual({ type: "heartbeat", window_focused: true });
});
