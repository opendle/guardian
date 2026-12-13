// Full stack as a parent uses it: Docker image + web UI, dev Mac app, installed extension.
// Steps share state and run in order. Start with `make e2e-stack` (e2e/run.sh).
import { expect, test, type BrowserContext, type Page } from "@playwright/test"
import { readFileSync } from "node:fs"
import { join } from "node:path"
import * as L from "./lib"

test.describe.configure({ mode: "serial" })

const MARK_ROBER = "https://www.youtube.com/watch?v=hFZFjoX2cGg"
const MRBEAST = "https://www.youtube.com/watch?v=0e3GPea1Tyg"
const EXT_PAGE = /^chrome-extension:\/\/[a-p]{32}\/blocked\.html/

async function restriction(page: Page) {
  await expect
    .poll(() => page.frame({ url: EXT_PAGE })?.getByRole("heading").isVisible().catch(() => false), {
      timeout: 150_000,
    })
    .toBe(true)
  return page.frame({ url: EXT_PAGE })!
}

let parent: Page
let mac: L.MacApp
let pages: L.PageServer
let push: L.PushReceiver
let kid: BrowserContext
let tab: Page
const ids = { alice: "", leo: "", device: "" }

type Entry = { type: string; seconds?: number; background?: boolean; subject?: { key: string } }

async function api<T>(path: string): Promise<T> {
  const r = await parent.request.get(path)
  expect(r.ok(), `${path} ${r.status()}`).toBe(true)
  return (await r.json()) as T
}

const timeline = async (kidId: string) =>
  (await api<{ entries: Entry[] }>(`/api/kids/${kidId}/timeline`)).entries

interface DeviceOut {
  id: string
  status: string
  extension: { status: string }
  open_alerts: { kind: string }[]
}
const device = async () => (await api<DeviceOut[]>("/api/devices")).find((d) => d.id === ids.device)!

async function openKid(name: string, tabName?: string) {
  await parent.goto("/")
  await parent.getByRole("navigation", { name: "Kids" }).getByRole("link", { name: new RegExp(`^${name}`) }).click()
  await expect(parent.getByRole("heading", { level: 1, name: new RegExp(`^${name}`) })).toBeVisible()
  if (tabName) await parent.getByRole("link", { name: tabName, exact: true }).click()
  else await expect(parent.locator("main .skeleton")).toHaveCount(0)
}

async function pairingCode(kidName: string, deviceName: string): Promise<string> {
  await openKid(kidName, "Devices")
  await parent.getByRole("button", { name: "Add device" }).click()
  await parent.getByLabel("Device name").fill(deviceName)
  await parent.getByRole("button", { name: "Get pairing code" }).click()
  const code = await parent.getByTestId("pairing-code").innerText()
  return code.match(/[2-9A-Z]{4}-[2-9A-Z]{4}/)![0]
}

/** Creates a group in the Rules UI: website matchers, then a schedule painted all week, or a daily limit. */
async function newGroup(name: string, hosts: string[], rule: { paint?: string; blockAfter?: number }) {
  await parent.goto("/rules")
  await parent.getByRole("button", { name: "New group" }).click()
  await parent.getByRole("dialog").getByRole("textbox", { name: "Name" }).fill(name)
  await parent.getByRole("dialog").getByRole("button", { name: "Create" }).click()
  await expect(parent.getByRole("textbox", { name: "Group name" })).toHaveValue(name)
  for (const h of hosts) {
    await parent.getByRole("textbox", { name: "App or site" }).fill(h)
    await parent.getByRole("combobox", { name: "Kind" }).selectOption({ label: "Website" })
    await parent.getByRole("button", { name: "Add" }).click()
    await expect(parent.getByRole("listitem").filter({ hasText: h })).toBeVisible()
  }
  const policy = parent.getByTestId("policy").first()
  if (rule.paint) {
    await policy.getByRole("radio", { name: rule.paint }).click()
    const box = (await policy.getByTestId("week-area").boundingBox())!
    await parent.mouse.move(box.x + 2, box.y + 4)
    await parent.mouse.down()
    await parent.mouse.move(box.x + box.width - 2, box.y + box.height - 4, { steps: 8 })
    await parent.mouse.up()
  }
  if (rule.blockAfter) {
    await policy.getByRole("button", { name: "Time limit" }).click()
    await policy.getByRole("spinbutton", { name: "Challenge after minutes" }).fill("")
    await policy.getByRole("spinbutton", { name: "Block after minutes" }).fill(String(rule.blockAfter))
  }
  const save = policy.getByRole("button", { name: "Save" })
  if (await save.isVisible()) await save.click()
  await expect(parent.locator(".toast", { hasText: "Saved" })).toBeVisible()
}

/** Waits for the server decision for a URL (decision log). */
async function decision(url: string, final = true): Promise<L.CheckRow> {
  let row: L.CheckRow | null = null
  await expect
    .poll(() => (row = L.lastCheck(`web:${url}`)) && (!final || !row.llm_pending), {
      timeout: 40_000,
      message: `decision for ${url}`,
    })
    .toBeTruthy()
  return row!
}

test.beforeAll(async ({ browser }) => {
  pages = await L.PageServer.start()
  push = await L.PushReceiver.start()
  const ctx = await browser.newContext({
    baseURL: L.E.base,
    timezoneId: "Europe/Paris",
    viewport: { width: 1280, height: 860 },
  })
  parent = await ctx.newPage()
  await L.virtualAuthenticator(parent)
  mac = new L.MacApp()
})

test.afterAll(async () => {
  await kid?.close()
  await mac?.stop("SIGINT")
  pages?.close()
  push?.close()
})

test("parent signs up with a passkey from an invite", async () => {
  const link = L.admin("invite", "--name", "Parent").match(/http\S+\/invite\/\S+/)![0]
  await parent.goto(link)
  await expect(parent.getByRole("heading", { name: "Welcome, Parent" })).toBeVisible()
  await parent.getByRole("button", { name: "Create passkey" }).click()
  await expect(parent.getByRole("heading", { name: "Live" })).toBeVisible()
  // The PWA posts its PushSubscription here; ours points to the local push service.
  expect((await parent.request.post("/api/push/subscriptions", { data: push.subscription() })).status()).toBe(204)
  expect((await parent.request.patch("/api/settings", { data: { silent_after_minutes: 2 } })).ok()).toBe(true)
})

test("parent adds two kids", async () => {
  for (const [name, birthdate] of [
    ["Alice", "2014-05-12"],
    ["Leo", "2017-09-03"],
  ]) {
    await parent.goto("/settings")
    await parent.getByRole("button", { name: "Add", exact: true }).first().click()
    const d = parent.getByRole("dialog")
    await d.getByLabel("Name").fill(name)
    await d.getByLabel("Birthdate").fill(birthdate)
    await d.getByRole("button", { name: "Add" }).click()
    await expect(d).toBeHidden()
  }
  const kids = await api<{ id: string; name: string; age: number; color: string }[]>("/api/kids")
  expect(new Set(kids.map((k) => k.color)).size).toBe(2)
  ids.alice = kids.find((k) => k.name === "Alice")!.id
  ids.leo = kids.find((k) => k.name === "Leo")!.id
  expect(kids.find((k) => k.name === "Alice")!.age).toBe(12)
})

test("dev Mac app pairs with the code from the web UI", async () => {
  const code = await pairingCode("Alice", "Alice MacBook")
  mac.start()
  await mac.waitLog(/extension socket on 127\.0\.0\.1:47801/)
  mac.ax("pair", L.E.base, code)
  await mac.waitLog(/paired with Alice as Alice MacBook/)
  await expect(parent.getByRole("dialog").getByRole("heading", { name: "Paired" })).toBeVisible()
  await L.shot(parent, "01-paired")
  mac.ax("press", "Continue")
  const devices = await api<DeviceOut[]>("/api/devices")
  ids.device = devices.find((d) => d.status === "online")!.id
})

test("parent sets rules in the web UI", async () => {
  await newGroup("E2E Block", ["games.test", "casino.test"], { paint: "Block" })
  await newGroup("E2E Challenge", ["social.test"], { paint: "Challenge" })
  await newGroup("E2E Limit", ["videos.test"], { blockAfter: 1 })

  // Video streaming (includes YouTube): seeded with "AI decides" all day and daily limits, off.
  await parent.goto("/rules")
  await parent.getByRole("link", { name: /^Video streaming/ }).click()
  const policy = parent.getByTestId("policy").first()
  const toggle = parent.waitForResponse((response) =>
    response.url().includes("/api/policies/") && response.request().method() === "PATCH",
  )
  await policy.getByRole("switch").click()
  expect((await toggle).ok()).toBe(true)
  await expect(policy.getByText("On", { exact: true })).toBeVisible()

  await parent.goto("/settings")
  const instructions = parent.getByRole("textbox", { name: "Instructions for the AI, all kids" })
  await instructions.fill(
    "Science, engineering and learning videos are fine. Block attention-grabbing entertainment such as MrBeast, pranks and challenge videos.",
  )
  await parent.getByRole("button", { name: "Save" }).click()
  await expect
    .poll(async () => (await api<{ global_instructions: string }>("/api/settings")).global_instructions)
    .toContain("MrBeast")

  const groups = await api<{ name: string; policies: { enabled: boolean; schedule: unknown[]; limits: unknown[] }[] }[]>(
    "/api/groups",
  )
  const by = (n: string) => groups.find((g) => g.name === n)!.policies[0]!
  expect(by("E2E Block").schedule).toContainEqual(expect.objectContaining({ weekdays: 127, action: "block" }))
  expect(by("E2E Challenge").schedule).toContainEqual(expect.objectContaining({ action: "challenge" }))
  expect(by("E2E Limit").limits).toContainEqual(expect.objectContaining({ block_after_minutes: 1 }))
  expect(by("Video streaming").enabled).toBe(true)
})

test("kid Chrome loads the installed extension; the setup window sees it", async () => {
  const cfg = JSON.parse(readFileSync(join(L.EXTENSION_DIR, "config.json"), "utf8")) as { port: number }
  expect(cfg.port).toBe(47801)
  const from = mac.mark()
  kid = await L.kidBrowser({ pagePort: pages.port, extension: true, headless: true })
  tab = kid.pages()[0] ?? (await kid.newPage())
  await mac.waitLog(/extension .* connected, version/, from)
  mac.ax("press", "Done")
})

test("allow: a page with no rule opens", async () => {
  await tab.goto("http://home.test/")
  const d = await decision("http://home.test/")
  expect(d.decision).toBe("allow")
  expect(await L.hasGuard(tab)).toBe(false)
})

test("challenge: kid continues, parent gets a push and sees it in the timeline", async () => {
  await tab.goto("http://social.test/feed")
  await expect.poll(() => L.hasGuard(tab)).toBe(true)
  await tab.waitForTimeout(500)
  await L.shot(tab, "02-challenge")
  await (await restriction(tab)).getByRole("button", { name: "Continue" }).click()
  await expect.poll(() => L.hasGuard(tab)).toBe(false)

  const p = await push.waitFor((m) => m.type === "challenge_continue")
  expect(p).toMatchObject({ kid_id: ids.alice, url: `/kids/${ids.alice}` })
  expect(p.title).toContain("Alice continued to social.test")

  await parent.goto(p.url)
  await expect(parent.locator(".entry.k-challenge", { hasText: "Continued" }).first()).toBeVisible()
  await L.shot(parent, "03-timeline-challenge")
})

test("block: kid asks a parent, parent approves in the web UI, page opens", async () => {
  await tab.goto("http://games.test/play")
  const guard = await restriction(tab)
  await guard.getByRole("button", { name: "Ask a parent" }).click()
  await guard.getByPlaceholder("Add a message").fill("Homework is done")
  await guard.getByRole("button", { name: "Send" }).click()
  await L.shot(tab, "04-block-waiting")

  const p = await push.waitFor((m) => m.type === "access_request")
  expect(p.actions?.map((a) => a.action)).toEqual(expect.arrayContaining(["deny"]))
  await parent.goto(p.url)
  const card = parent.getByTestId("request").filter({ hasText: "Homework is done" })
  await expect(card).toBeVisible()
  await L.shot(parent, "05-request")
  await card.getByRole("button", { name: "30 min" }).click()

  await expect(tab).toHaveURL("http://games.test/play", { timeout: 15_000 })
  await expect.poll(() => L.hasGuard(tab)).toBe(false)
})

test("deny: parent refuses, the block page says so", async () => {
  await tab.goto("http://casino.test/")
  const guard = await restriction(tab)
  await guard.getByRole("button", { name: "Ask a parent" }).click()
  await guard.getByRole("button", { name: "Send" }).click()
  const p = await push.waitFor((m) => m.type === "access_request" && m.title.includes("casino.test"))
  await parent.goto(p.url)
  await parent.getByTestId("request").filter({ hasText: "casino.test" }).getByRole("button", { name: "Deny" }).click()
  await expect(guard.getByRole("status")).toHaveText("A parent said no")
  await L.shot(tab, "06-block-denied")
  await expect(guard.getByRole("heading")).toBeVisible()
})

test("a full unlock restores blocked tabs in place and a group block checks them again", async () => {
  await tab.evaluate(() => (document.body.dataset.draft = "unfinished work"))
  const other = await kid.newPage()
  await other.goto("http://casino.test/other")
  await restriction(other)
  await openKid("Alice")
  const modal = parent.getByRole("dialog")
  await parent.getByRole("button", { name: "Unlock", exact: true }).click()
  await modal.getByRole("button", { name: "Unlock for 30 min" }).click()
  for (const page of [tab, other]) await expect.poll(() => L.hasGuard(page)).toBe(false)
  expect(await tab.evaluate(() => document.body.dataset.draft)).toBe("unfinished work")
  await other.goto("http://home.test/study")
  await parent.getByRole("button", { name: "Block except…" }).click()
  await modal.getByRole("button", { name: "Education" }).click()
  await modal.getByRole("button", { name: "Start block" }).click()
  const guard = await restriction(other)
  await expect(guard.getByText(/limited access to Education/)).toBeVisible()
  await parent.locator(".active-block").click()
  await modal.getByRole("button", { name: "End block" }).click()
  await expect.poll(() => L.hasGuard(other)).toBe(false)
  await other.close()
  await tab.bringToFront()
  await restriction(tab)
  expect(await tab.evaluate(() => document.body.dataset.draft)).toBe("unfinished work")
})

test("AI decides on real YouTube videos (live LLM)", async () => {
  test.skip(!L.E.llm, "set E2E_LLM=1 (real LLM calls)")
  test.setTimeout(180_000)
  await tab.goto(MARK_ROBER)
  const good = await decision(MARK_ROBER)
  await tab.goto(MRBEAST)
  const bad = await decision(MRBEAST)
  console.log(`LLM: Mark Rober ${good.decision}/${good.source}, MrBeast ${bad.decision}/${bad.source}`)
  expect(good.source).toBe("llm")
  expect(good.decision).toBe("allow")
  expect(bad.source).toBe("llm")
  expect(["block", "challenge"]).toContain(bad.decision)
  await restriction(tab)
  await L.shot(tab, "07-youtube-mrbeast")
  await openKid("Alice")
  await L.shot(parent, "08-timeline-llm")
})

test("on-screen time: background tab does not count; usage limit blocks", async () => {
  test.setTimeout(240_000)
  const bg = tab
  await bg.goto("http://home.test/background?media=1")
  const fg = await kid.newPage()
  await fg.goto("http://videos.test/watch?media=1")
  await fg.bringToFront()
  const started = Date.now()

  // Live page: Alice is on videos.test now.
  await parent.goto("/")
  await expect(parent.locator(".kpanel", { hasText: "Alice" }).locator(".now-title")).toContainText("videos.test", {
    timeout: 20_000,
  })
  await L.shot(parent, "09-live-alice")

  // Limit: 1 min a day, then block.
  await restriction(fg)
  const onScreen = (Date.now() - started) / 1000
  console.log(`blocked after ${onScreen.toFixed(0)} s on screen`)
  expect(onScreen).toBeGreaterThan(55)
  await L.shot(fg, "10-limit-block")
  const limit = L.lastCheck("web:http://videos.test/watch?media=1")
  expect(limit).toMatchObject({ decision: "block", source: "rule" })

  // On-screen time only: background media segments are recorded but do not count.
  const sum = async (key: string) =>
    (await timeline(ids.alice))
      .filter((x) => x.type === "activity" && !x.background && x.subject?.key === key)
      .reduce((n, x) => n + (x.seconds ?? 0), 0)
  // The last segment upload follows the block within a few seconds.
  await expect.poll(() => sum("web:http://videos.test/watch?media=1"), { timeout: 30_000 }).toBeGreaterThanOrEqual(55)
  const fgSeconds = await sum("web:http://videos.test/watch?media=1")
  const bgSeconds = await sum("web:http://home.test/background?media=1")
  console.log(`timeline: foreground ${fgSeconds} s, background ${bgSeconds} s`)
  expect(fgSeconds).toBeLessThanOrEqual(onScreen + 5)
  expect(bgSeconds).toBeLessThanOrEqual(5)
  await openKid("Alice")
  await L.shot(parent, "11-timeline-durations")
  await fg.close()
})

test("extension missing: parent sees the alert", async () => {
  test.setTimeout(180_000)
  await parent.request.patch("/api/settings", { data: { extension_missing_seconds: 5 } })
  // Chrome for Testing with a window and no extension. The dev app shows its overlay for a few seconds.
  await kid.close()
  const from = mac.mark()
  const bare = await L.kidBrowser({ pagePort: pages.port, extension: false, headless: false })
  await (bare.pages()[0] ?? (await bare.newPage())).goto("http://home.test/no-extension")
  await mac.waitLog(/extension missing since/, from, 60_000)
  await bare.close()
  await expect.poll(async () => (await device()).open_alerts.map((a) => a.kind), { timeout: 30_000 }).toContain(
    "extension_missing",
  )
  const p = await push.waitFor((m) => m.type === "device_alert" && m.tag === `alert-${ids.device}-extension_missing`)
  expect(p.url).toBe(`/devices/${ids.device}`)
  await parent.goto(p.url)
  await expect(parent.getByText("Extension missing").first()).toBeVisible({ timeout: 90_000 })
  await L.shot(parent, "12-extension-missing")

  // The extension is back: the alert closes.
  kid = await L.kidBrowser({ pagePort: pages.port, extension: true, headless: true })
  tab = kid.pages()[0] ?? (await kid.newPage())
  await tab.goto("http://home.test/back")
  await mac.waitLog(/extension back/, from, 30_000)
  await expect.poll(async () => (await device()).open_alerts.map((a) => a.kind), { timeout: 30_000 }).not.toContain(
    "extension_missing",
  )
})

test("live page: two kids update in real time", async () => {
  const code = await pairingCode("Leo", "Leo iMac")
  const leo = await L.FakeDevice.pair(code)
  await parent.goto("/")
  const leoPanel = parent.locator(".kpanel", { hasText: "Leo" })
  await expect(leoPanel).toBeVisible()
  const now = new Date()
  const iso = (d: Date) => d.toISOString()
  expect(
    await leo.post("/usage", {
      sent_at: iso(now),
      segments: [
        {
          id: crypto.randomUUID(),
          subject: { kind: "web", url: "https://www.khanacademy.org/math", title: "Math | Khan Academy", meta: {} },
          started_at: iso(new Date(now.getTime() - 30_000)),
          ended_at: iso(now),
          open: true,
        },
      ],
    }),
  ).toBe(200)
  await expect(leoPanel.locator(".now-title")).toContainText("Khan Academy", { timeout: 5_000 })
  await expect(parent.locator(".kpanel")).toHaveCount(2)
  await L.shot(parent, "13-live-two-kids")
})

test("Mac app quits: parent sees 'App stopped' and gets a push", async () => {
  await mac.stop("SIGTERM")
  await expect.poll(async () => (await device()).status, { timeout: 20_000 }).toBe("stopped")
  await push.waitFor((m) => m.type === "device_alert" && m.device_id === ids.device && m.body.includes("quit"))
  await openKid("Alice", "Devices")
  await expect(parent.getByText("App stopped").first()).toBeVisible()
  await L.shot(parent, "14-app-stopped")

  // Restart (still paired): the alert closes.
  mac.start()
  await expect.poll(async () => (await device()).status, { timeout: 30_000 }).toBe("online")
  expect((await device()).open_alerts.map((a) => a.kind)).not.toContain("quit")
})

test("kill -9: silent, then killed on restart", async () => {
  test.setTimeout(300_000)
  await mac.stop("SIGKILL")
  // silent_after_minutes = 2. Maintenance runs every 30 s.
  await expect.poll(async () => (await device()).status, { timeout: 200_000, intervals: [5_000] }).toBe("silent")
  // The status turns silent at once; the alert and its push wait for the next maintenance run.
  await push.waitFor(
    (m) => m.type === "device_alert" && m.device_id === ids.device && m.body.includes("No contact"),
    45_000,
  )
  await openKid("Alice", "Devices")
  await expect(parent.getByText("Silent").first()).toBeVisible()
  await L.shot(parent, "15-silent")

  mac.start()
  await expect.poll(async () => (await device()).status, { timeout: 30_000 }).toBe("online")
  await push.waitFor((m) => m.type === "device_alert" && m.device_id === ids.device && m.body.includes("clean exit"))
  await openKid("Alice")
  await expect(parent.getByText("App was force-quit").first()).toBeVisible()
  await expect(parent.getByText("Went silent").first()).toBeVisible()
  await L.shot(parent, "16-timeline-killed")
})
