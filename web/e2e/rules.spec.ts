import { expect, test } from "@playwright/test"
import { kids } from "./helpers"

test("focus the group name when the dialog opens", async ({ page }) => {
  await page.goto("/rules")
  const open = page.getByRole("button", { name: "New group" })
  const name = page.getByRole("dialog").getByRole("textbox", { name: "Name" })
  // A key press before the groups load is lost.
  await expect(page.getByRole("link", { name: /^Games/ })).toBeVisible()

  await open.press("Enter")
  await expect(name).toBeFocused()
  await page.keyboard.type("Test group")
  await expect(name).toHaveValue("Test group")

  await page.keyboard.press("Escape")
  await expect(open).toBeFocused()
  await open.press("Enter")
  await expect(name).toBeFocused()
})

test("edit a weekly schedule and a limit, then preview the decision", async ({ page, request }) => {
  await page.goto("/rules")
  await page.getByRole("link", { name: /^Games/ }).click()
  await expect(page.getByRole("textbox", { name: "Group name" })).toHaveValue("Games")

  const policy = page.getByTestId("policy").first()
  // Turn the policy on.
  await policy.getByRole("switch").click()
  await expect(policy.getByText("On", { exact: true })).toBeVisible()

  // Paint "Block" on Mon–Fri, 08:00–12:00.
  await policy.getByRole("radio", { name: "Block" }).click()
  const area = policy.getByTestId("week-area")
  const box = (await area.boundingBox())!
  const x = (h: number) => box.x + (h / 24) * box.width + 2
  const y = (d: number) => box.y + ((d + 0.5) / 7) * box.height
  await page.mouse.move(x(8), y(0))
  await page.mouse.down()
  await page.mouse.move(x(10), y(2), { steps: 5 })
  await page.mouse.move(x(11.8), y(4), { steps: 5 })
  await expect(policy.getByTestId("wk-drag-time")).toHaveText("Mon–Fri · 08:00–12:00")
  await page.mouse.up()
  await expect(policy.getByText("08:00–12:00").first()).toBeVisible()

  // Change the daily challenge limit.
  await policy.getByRole("spinbutton", { name: "Challenge after minutes" }).fill("30")
  await policy.getByRole("button", { name: "Save" }).click()
  await expect(page.locator(".toast", { hasText: "Saved" })).toBeVisible()

  const groups = await (await request.get("/api/groups")).json()
  const games = groups.find((g: { name: string }) => g.name === "Games")
  const p = games.policies[0]
  expect(p.enabled).toBe(true)
  expect(p.schedule).toContainEqual(
    expect.objectContaining({ weekdays: 31, start: "08:00", end: "12:00", action: "block" }),
  )
  expect(p.limits[0].challenge_after_minutes).toBe(30)

  // Rules list summarises it.
  await page.getByRole("link", { name: "Rules" }).first().click()
  const row = page.getByRole("link", { name: /^Games/ })
  await expect(row.getByText("Challenge after 30 min a day")).toBeVisible()

  // Preview: most restrictive wins, with the reason.
  const [alice] = (await kids(request)).filter((k) => k.name === "Alice")
  expect(alice).toBeTruthy()
  await page.getByRole("textbox", { name: "Website" }).fill("www.tiktok.com")
  await page.getByRole("button", { name: "Check" }).click()
  await expect(page.getByTestId("verdict")).toContainText("Challenged")
  await expect(page.locator(".why li.win")).toContainText("Social networks")
})

test("sort an unknown site into a group", async ({ page }) => {
  await page.goto("/rules/sort")
  const site = page.getByRole("link", { name: "lichess.org", exact: true })
  await expect(site).toHaveAttribute("href", "https://lichess.org/")
  await expect(site).toHaveAttribute("target", "_blank")
  const row = page.getByRole("button", { name: /lichess\.org/ })
  await row.click()
  await page.getByRole("dialog").getByRole("button", { name: "Education" }).click()
  await expect(page.locator(".toast", { hasText: "lichess.org added to Education" })).toBeVisible()
  await expect(row).toBeHidden()
})

test("select a range with shift-click, ignore it, then restore it", async ({ page }) => {
  await page.goto("/rules/sort")
  const boxes = page.locator(".sort-list .sort-check")
  await expect(boxes.first()).toBeVisible()
  const n = await boxes.count()
  await boxes.nth(0).click()
  await boxes.nth(2).click({ modifiers: ["Shift"] })
  await expect(page.locator(".sort-count")).toHaveText("3")
  await page.getByRole("toolbar").getByRole("button", { name: "Ignore" }).click()
  await expect(page.locator(".toast", { hasText: "3 items ignored" })).toBeVisible()
  await expect(boxes).toHaveCount(n - 3)

  await page.getByRole("button", { name: "Ignored", exact: true }).click()
  await expect(boxes).toHaveCount(3)
  await boxes.nth(0).click()
  await page.getByRole("checkbox", { name: "Select all" }).click()
  await page.getByRole("toolbar").getByRole("button", { name: "Restore" }).click()
  await expect(page.getByText("Nothing ignored")).toBeVisible()
})

test("add a terminal command to a group and preview it", async ({ page }) => {
  await page.goto("/rules")
  await page.getByRole("button", { name: "App", exact: true }).click()
  await page.getByRole("combobox", { name: "App" }).fill("Claude Code")
  await page.getByRole("button", { name: "Check" }).click()
  await expect(page.locator(".why")).toContainText("AI chat")

  await page.getByRole("link", { name: /^Dev tools/ }).click()
  await page.getByRole("textbox", { name: "App or site" }).fill("aider")
  await expect(page.locator('select[aria-label="Kind"] option:checked')).toHaveText("Terminal command")
  await page.getByRole("button", { name: "Add" }).click()
  await expect(page.locator(".matcher-list")).toContainText("aider")
})
