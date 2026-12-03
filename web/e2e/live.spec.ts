import { expect, test } from "@playwright/test"
import { kids, pairDevice, uuid } from "./helpers"

test("live view shows kids and updates in real time", async ({ page, request }) => {
  await page.goto("/")
  const alice = page.locator(".kpanel", { hasText: "Alice" })
  const leo = page.locator(".kpanel", { hasText: "Leo" })
  await expect(alice).toBeVisible()
  await expect(leo).toBeVisible()
  await expect(leo.getByText("Extension missing", { exact: true })).toBeVisible()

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
