// Screenshots of every screen (phone 390×844, desktop 1440×900, wide 1920×1080, light and dark) to out/screenshots/.
// Run: make -C web screenshots
import { expect, test, type Browser, type Page } from "@playwright/test"
import { mkdirSync } from "node:fs"
import { AUTH } from "../playwright.config"

const OUT = "out/screenshots"
mkdirSync(OUT, { recursive: true })

const SIZES = [
  { name: "phone", viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true },
  { name: "desktop", viewport: { width: 1440, height: 900 }, isMobile: false, hasTouch: false },
  { name: "wide", viewport: { width: 1920, height: 1080 }, isMobile: false, hasTouch: false },
] as const

async function shoot(
  browser: Browser,
  name: string,
  path: string,
  signedIn = true,
  act?: (page: Page) => Promise<void>,
) {
  for (const s of SIZES)
    for (const scheme of ["light", "dark"] as const) {
      const ctx = await browser.newContext({
        viewport: s.viewport,
        isMobile: s.isMobile,
        hasTouch: s.hasTouch,
        deviceScaleFactor: 2,
        colorScheme: scheme,
        timezoneId: "Europe/Paris",
        storageState: signedIn ? AUTH : undefined,
      })
      const page = await ctx.newPage()
      await page.goto(path)
      await page.waitForLoadState("networkidle").catch(() => {})
      await page.waitForTimeout(600)
      if (act) {
        await act(page)
        await page.waitForTimeout(500)
      }
      await page.screenshot({ path: `${OUT}/${name}-${s.name}-${scheme}.png` })
      await ctx.close()
    }
}

test("all screens", async ({ browser, request }) => {
  test.setTimeout(300_000)
  const kids = await (await request.get("/api/kids")).json()
  const groups = await (await request.get("/api/groups")).json()
  const pending = await (await request.get("/api/requests?status=pending")).json()
  expect(kids.length).toBeGreaterThan(0)
  const kid = kids[0].id
  const games = groups.find((g: { name: string }) => g.name === "Games") ?? groups[0]
  const yesterday = new Date(Date.now() - 86_400_000).toLocaleDateString("en-CA", {
    timeZone: "Europe/Paris",
  })
  await shoot(browser, "signin", "/", false)
  await shoot(browser, "install", "/install", false)
  await shoot(browser, "live", "/")
  await shoot(browser, "live-block", "/", true, async (page) => {
    await page.getByRole("button", { name: "Block except…" }).click()
    await page.getByRole("button", { name: "Education" }).click()
  })
  await shoot(browser, "kid-full-unlock", `/kids/${kid}`, true, async (page) => {
    await page.getByRole("button", { name: "Unlock", exact: true }).click()
  })
  await shoot(browser, "live-message", "/", true, async (page) => {
    await page
      .locator(".kpanel", { hasText: "Alice" })
      .locator(".kmsg.replied")
      .getByRole("button", { name: "Reply" })
      .click()
    await page.locator("dialog[open]").waitFor()
  })
  await shoot(browser, "requests", pending[0] ? `/requests/${pending[0].id}` : "/requests")
  await shoot(browser, "kid-timeline", `/kids/${kid}?date=${yesterday}`)
  await shoot(browser, "kid-stats", `/kids/${kid}/stats`)
  await shoot(browser, "kid-check", `/kids/${kid}/check`, true, async (page) => {
    await page.getByRole("textbox", { name: "Website" }).fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    await page.getByRole("button", { name: "Check" }).click()
    await page.getByTestId("verdict").waitFor({ timeout: 20_000 })
  })
  await shoot(browser, "kid-devices", `/kids/${kid}/devices`)
  await shoot(browser, "kid-unlock", `/kids/${kid}/devices`, true, async (page) => {
    await page.getByRole("button", { name: "Unlock code" }).click()
    await page.getByRole("button", { name: "30 min" }).click()
    await page.getByTestId("unlock-code").waitFor()
  })
  await shoot(browser, "kid-profile", `/kids/${kid}/profile`)
  await shoot(browser, "kid-explain", `/kids/${kid}?date=${yesterday}`, true, async (page) => {
    await page.getByRole("button", { name: "Events" }).click()
    await page.locator(".timeline .entry.k-decision time").first().click()
    await page.getByTestId("verdict").waitFor()
  })
  await shoot(browser, "rules", "/rules")
  await shoot(browser, "rules-preview", "/rules", true, async (page) => {
    await page.getByRole("textbox", { name: "Website" }).fill("www.tiktok.com")
    await page.getByRole("button", { name: "Check" }).click()
    await page.getByTestId("verdict").waitFor()
  })
  await shoot(browser, "group", `/rules/${games.id}`)
  await shoot(browser, "sort", "/rules/sort")
  await shoot(browser, "sort-select", "/rules/sort", true, async (page) => {
    const boxes = page.locator(".sort-list .sort-check")
    await boxes.nth(1).click()
    await boxes.nth(3).click({ modifiers: ["Shift"] })
  })
  await shoot(browser, "settings", "/settings")
})
