import { expect, test } from "@playwright/test"
import { kids } from "./helpers"

test("timeline day view with durations, events and explanations", async ({ page, request }) => {
  const [alice] = (await kids(request)).filter((k) => k.name === "Alice")
  await page.goto(`/kids/${alice!.id}`)
  await expect(page.getByRole("heading", { name: /Alice/ })).toBeVisible()
  await expect(page.locator(".daynav-label")).toHaveText("Today")

  await page.getByRole("button", { name: "Previous day" }).click()
  await expect(page.locator(".daynav-label")).toHaveText("Yesterday")
  await expect(page).toHaveURL(/date=\d{4}-\d{2}-\d{2}/)
  const list = page.locator(".timeline")
  await expect(list.locator(".entry.activity").first()).toBeVisible()
  await expect(list.locator(".entry.activity .dur").first()).toHaveText(/\d+ (s|min|h)/)
  await expect(page.locator(".ribbon .rb-block").first()).toBeVisible()
  const merged = list
    .locator(".entry.k-decision")
    .filter({ has: page.locator(".dur") })
    .first()
  await merged.locator("time").click()
  await expect(page.getByRole("dialog")).toContainText("on screen")
  await page.getByRole("dialog").getByRole("button", { name: "Close" }).click()

  // Events only, then open a decision to see why.
  await page.getByRole("button", { name: "Events" }).click()
  await expect(list.locator(".entry.activity")).toHaveCount(0)
  const decision = list.locator(".entry.k-decision").first()
  await decision.locator("time").click()
  const sheet = page.getByRole("dialog")
  await expect(sheet.getByTestId("verdict")).toBeVisible()
  await expect(sheet.getByRole("heading", { name: "Add to a group" })).toBeVisible()
  await sheet.getByRole("button", { name: "Close" }).click()

  await expect(list.locator(".entry.k-decision").getByText("Challenged", { exact: true })).toHaveCount(0)
  await list.locator(".entry.k-challenge time").first().click()
  await expect(sheet.getByTestId("verdict")).toContainText("Challenged")
  await sheet.getByRole("button", { name: "Close" }).click()

  // Stats.
  await page.getByRole("link", { name: "Stats" }).click()
  await expect(page.locator(".hero-num")).toHaveText(/\d+ (min|h)/)
  await expect(page.getByRole("heading", { name: "Groups" })).toBeVisible()
  await page.getByRole("button", { name: "Month" }).click()
  await expect(page.locator(".daynav-label")).toHaveText(/^[A-Z][a-z]+/)
})

test("add a device and show its pairing code", async ({ page, request }) => {
  const [leo] = (await kids(request)).filter((k) => k.name === "Leo")
  await page.goto(`/kids/${leo!.id}/devices`)
  await page.getByRole("button", { name: "Add device" }).click()
  const name = page.getByRole("dialog").getByRole("textbox", { name: "Device name" })
  await expect(name).toBeFocused()
  await page.keyboard.type("Leo MacBook")
  await page.getByRole("button", { name: "Get pairing code" }).click()
  await expect(page.getByTestId("pairing-code")).toContainText(/[A-Z0-9]{4}-[A-Z0-9]{4}/)
  const code = (await page.locator(".pc-value").textContent())!.trim()
  const pair = await request.post("/api/device/v1/pair", { data: { code, platform: "macos" } })
  expect(pair.ok()).toBeTruthy()
  await expect(page.getByRole("heading", { name: "Paired" })).toBeVisible({ timeout: 10_000 })
})

test("deep link to a device opens the kid devices tab", async ({ page, request }) => {
  const devices = await (await request.get("/api/devices")).json()
  await page.goto(`/devices/${devices[0].id}`)
  await expect(page).toHaveURL(/\/kids\/[^/]+\/devices#/)
  await expect(page.locator(".device.focused")).toBeVisible()
})
