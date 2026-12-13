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
  const earlier = page.locator(".row").filter({ hasText: "Approved 30 min" }).first()
  await expect(earlier.getByRole("link")).toHaveAttribute("href", "https://www.roblox.com/games/1")
  await earlier.getByRole("button", { name: /Details for/ }).click()
  await expect(page.getByRole("dialog")).toContainText("Just 20 minutes please")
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

test("always allow, always block, reason, unpair request, and re-pair code", async ({ page, request }) => {
  const [k] = (await kids(request)).filter((x) => x.name === "Leo")
  const dev = await pairDevice(request, k!.id, "Leo RePair Mac")

  // 1. Always allow with reason and Add to group.
  const idAllow = uuid()
  await dev.post("/access-requests", {
    id: idAllow,
    subject: { kind: "web", url: "https://science-lab.example/video", title: "Science Lab", meta: {} },
  })
  await page.goto(`/requests/${idAllow}`)
  const allowCard = page.getByTestId("request").filter({ hasText: "Science Lab" })
  await allowCard.getByRole("button", { name: "Add to group" }).click()
  const dialog = page.locator("dialog[open]")
  await dialog.getByRole("button", { name: "Education" }).click()
  await expect(dialog).toBeHidden()
  await allowCard.getByPlaceholder("Reason (optional)").fill("Good science site")
  await allowCard.getByRole("button", { name: "Always skip AI" }).click()
  await expect(allowCard).toBeHidden()
  const rAllow = await (await request.get(`/api/requests/${idAllow}`)).json()
  expect(rAllow.status).toBe("approved")
  expect(rAllow.permanent_action).toBe("allow")
  expect(rAllow.resolution_reason).toBe("Good science site")

  // 2. Always block with reason and kid-specific memory toggle.
  const idBlock = uuid()
  await dev.post("/access-requests", {
    id: idBlock,
    subject: { kind: "web", url: "https://spam-games.example/", title: "Spam Games", meta: {} },
  })
  await page.goto(`/requests/${idBlock}`)
  const blockCard = page.getByTestId("request").filter({ hasText: "Spam Games" })
  await blockCard.getByPlaceholder("Reason (optional)").fill("Too noisy")
  await blockCard.getByRole("button", { name: "Leo" }).click()
  await blockCard.getByRole("button", { name: "Always block" }).click()
  await expect(blockCard).toBeHidden()
  const rBlock = await (await request.get(`/api/requests/${idBlock}`)).json()
  expect(rBlock.status).toBe("denied")
  expect(rBlock.permanent_action).toBe("block")
  expect(rBlock.resolution_reason).toBe("Too noisy")

  // 3. Unpair request -> approve -> New pairing code shows code, not "Paired".
  const idUnpair = uuid()
  await dev.post("/access-requests", {
    id: idUnpair,
    subject: { kind: "app", bundle_id: "guardian.unpair", app_name: "Unpair Mac" },
  })
  await page.goto(`/requests/${idUnpair}`)
  const unpairCard = page.getByTestId("request").filter({ hasText: "Unpair Mac" })
  await unpairCard.getByRole("button", { name: "Unpair", exact: true }).click()
  await expect(unpairCard).toBeHidden()

  await page.goto(`/kids/${k!.id}/devices`)
  const devCard = page.locator(".device", { hasText: "Leo RePair Mac" })
  await expect(devCard.getByText("Unpaired")).toBeVisible()
  await devCard.getByRole("button", { name: "New pairing code" }).click()
  const pairingCode = page.getByTestId("pairing-code")
  await expect(pairingCode).toBeVisible()
  await expect(page.getByRole("heading", { name: "Paired", exact: true })).toBeHidden()

  // 4. AI preferences from comments exposed below Instructions for the AI in Settings and Kid Profile.
  await page.goto("/settings")
  await expect(page.getByLabel("AI preferences from comments, all kids")).toBeVisible()
  await page.goto(`/kids/${k!.id}/profile`)
  await expect(page.getByLabel("AI preferences from comments")).toBeVisible()
})
