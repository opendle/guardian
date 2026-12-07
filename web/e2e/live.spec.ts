import { expect, test } from "@playwright/test"
import { kids, pairDevice, uuid } from "./helpers"

test("live view shows kids and updates in real time", async ({ page, request }) => {
  await page.goto("/")
  const alice = page.locator(".kpanel", { hasText: "Alice" })
  const leo = page.locator(".kpanel", { hasText: "Leo" })
  await expect(alice).toBeVisible()
  await expect(leo).toBeVisible()
  await expect(leo.locator(".kp-devices").getByText("Extension missing", { exact: true })).toBeVisible()

  const [k] = (await kids(request)).filter((x) => x.name === "Alice")
  const dev = await pairDevice(request, k!.id, "Alice test Mac")
  const now = Date.now()
  const res = await dev.post("/usage", {
    sent_at: new Date(now).toISOString(),
    segments: [
      {
        id: uuid(),
        subject: {
          kind: "web",
          url: "https://www.khanacademy.org/math",
          title: "Fractions | Khan Academy",
          meta: {},
        },
        started_at: new Date(now - 95_000).toISOString(),
        ended_at: new Date(now).toISOString(),
        open: true,
      },
    ],
  })
  expect(res.ok()).toBeTruthy()
  await expect(alice.locator(".now-title")).toHaveText("Fractions | Khan Academy")
  await expect(alice.locator(".now-timer")).toHaveText(/^1:3\d$/)
  await expect(alice.getByText("Alice test Mac")).toBeVisible()

  // Pick one kid only.
  await page.getByRole("group", { name: "Kids" }).getByRole("button", { name: "Leo" }).click()
  await expect(alice).toBeHidden()
  await expect(leo).toBeVisible()
  await page.getByRole("button", { name: "Everyone" }).click()
  await expect(alice).toBeVisible()
})

test("send message to multiple kids, receive reply and ack live", async ({ page, request }) => {
  await page.goto("/")
  const alicePanel = page.locator(".kpanel", { hasText: "Alice" })
  const leoPanel = page.locator(".kpanel", { hasText: "Leo" })
  await expect(alicePanel).toBeVisible()
  await expect(leoPanel).toBeVisible()

  const allKids = await kids(request)
  const alice = allKids.find((k) => k.name === "Alice")!
  const leo = allKids.find((k) => k.name === "Leo")!
  const aliceDev = await pairDevice(request, alice.id, "Alice msg Mac")
  const leoDev = await pairDevice(request, leo.id, "Leo msg Mac")

  // Send a message to everyone from the Live header.
  await page.getByRole("button", { name: "Message", exact: true }).click()
  const dialog = page.locator("dialog[open]")
  await expect(dialog).toBeVisible()
  await dialog.getByRole("textbox", { name: "Message" }).fill("Lunch in 5 minutes!")
  await dialog.getByRole("button", { name: "Send to everyone" }).click()
  await expect(dialog).toBeHidden()
  await expect(alicePanel.locator(".kmsg")).toContainText("Lunch in 5 minutes!")
  await expect(leoPanel.locator(".kmsg")).toContainText("Lunch in 5 minutes!")

  // Fetch active messages so devices can respond.
  const active = (await (await request.get("/api/messages")).json()) as { id: string; kid_id: string }[]
  const aliceMsg = active.find((m) => m.kid_id === alice.id)!
  const leoMsg = active.find((m) => m.kid_id === leo.id)!

  // Leo taps "Got it".
  const ackRes = await leoDev.post(`/messages/${leoMsg.id}/respond`, { action: "ack" })
  expect(ackRes.ok()).toBeTruthy()
  await expect(leoPanel.locator(".kmsg")).toContainText("Got it")

  // Alice replies.
  const repRes = await aliceDev.post(`/messages/${aliceMsg.id}/respond`, {
    action: "reply",
    body: "Washing my hands now!",
  })
  expect(repRes.ok()).toBeTruthy()
  await expect(alicePanel.locator(".kmsg.replied")).toContainText("Washing my hands now!")

  // Parent clicks Reply on Alice's reply card -> opens composer pre-filled with quote for Alice.
  await alicePanel.locator(".kmsg.replied").getByRole("button", { name: "Reply" }).click()
  await expect(dialog).toBeVisible()
  await expect(dialog.locator(".msg-quote")).toContainText("Washing my hands now!")
  await dialog.getByRole("textbox", { name: "Message" }).fill("Great, see you downstairs!")
  await dialog.getByRole("button", { name: "Send to Alice" }).click()
  await expect(dialog).toBeHidden()
  await expect(alicePanel.locator(".kmsg")).toContainText("Great, see you downstairs!")

  // Dismiss Alice's message.
  await alicePanel.locator(".kmsg").getByRole("button", { name: "Dismiss message" }).click()
  await expect(alicePanel.locator(".kmsg")).toBeHidden()
})

test("PWA: manifest, icons and service worker", async ({ page, request }) => {
  await page.goto("/")
  const manifest = await (await request.get("/manifest.webmanifest")).json()
  expect(manifest.display).toBe("standalone")
  for (const icon of manifest.icons) expect((await request.get(icon.src)).ok()).toBeTruthy()
  expect((await request.get("/apple-touch-icon.png")).ok()).toBeTruthy()
  await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveAttribute("href", "/apple-touch-icon.png")
  const active = await page.evaluate(() => navigator.serviceWorker.ready.then((r) => !!r.active))
  expect(active).toBe(true)
  // SPA fallback for deep links.
  const deep = await request.get("/kids/unknown/stats")
  expect(await deep.text()).toContain('id="root"')
})
