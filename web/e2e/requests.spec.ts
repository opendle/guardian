import { expect, test } from "@playwright/test"
import { kids, pairDevice, uuid } from "./helpers"

test("approve and deny access requests", async ({ page, request }) => {
  const [k] = (await kids(request)).filter((x) => x.name === "Leo")
  const dev = await pairDevice(request, k!.id, "Leo test Mac")
  const ask = async (url: string, title: string, message: string) => {
    const r = await dev.post("/access-requests", {
      id: uuid(),
      subject: { kind: "web", url, title, meta: {} },
      message,
    })
    expect(r.status()).toBe(201)
    return (await r.json()).request_id as string
  }
  const id1 = await ask("https://www.roblox.com/games/1", "Roblox", "Just 20 minutes please")
  const id2 = await ask("https://poki.com/", "Poki", "Homework done")

  await page.goto("/requests")
  const card1 = page.getByTestId("request").filter({ hasText: "Just 20 minutes please" })
  await expect(card1).toBeVisible()
  await expect(page.getByRole("link", { name: /Requests/ }).locator(".badge")).toHaveText(/\d+/)
  await card1.getByRole("button", { name: "30 min" }).click()
  await expect(card1).toBeHidden()
  const r1 = await (await request.get(`/api/requests/${id1}`)).json()
  expect(r1.status).toBe("approved")
  expect(new Date(r1.grant.ends_at).getTime() - new Date(r1.grant.starts_at).getTime()).toBe(30 * 60_000)

  // Deep link from a notification.
  await page.goto(`/requests/${id2}`)
  const card2 = page.getByTestId("request").filter({ hasText: "Homework done" })
  await expect(card2).toHaveClass(/focused/)
  await card2.getByRole("button", { name: "Deny" }).click()
  await expect(card2).toBeHidden()
  expect((await (await request.get(`/api/requests/${id2}`)).json()).status).toBe("denied")
  await expect(page.getByText("Approved 30 min").first()).toBeVisible()
})

test("a new request shows a toast on any page", async ({ page, request }) => {
  const [k] = (await kids(request)).filter((x) => x.name === "Alice")
  const dev = await pairDevice(request, k!.id, "Alice toast Mac")
  await page.goto("/rules")
  await expect(page.getByRole("heading", { name: "Rules" })).toBeVisible()
  await page.waitForTimeout(500)
  await dev.post("/access-requests", {
    id: uuid(),
    subject: { kind: "app", bundle_id: "com.mojang.minecraftlauncher", app_name: "Minecraft" },
  })
  const toast = page.locator(".toast", { hasText: "Minecraft" })
  await expect(toast).toBeVisible()
  await toast.getByRole("button", { name: "Review" }).click()
  await expect(page).toHaveURL(/\/requests\//)
})
