import { expect, test as setup } from "@playwright/test"
import { AUTH } from "../playwright.config"
import { inviteUrl, virtualAuthenticator } from "./helpers"

setup("register a passkey from an invite, sign out, sign in", async ({ page }) => {
  await virtualAuthenticator(page)
  await page.goto(inviteUrl("Vincent"))
  await expect(page.getByRole("heading", { name: "Welcome, Vincent" })).toBeVisible()
  await page.getByRole("button", { name: "Create passkey" }).click()
  await expect(page.getByRole("heading", { name: "Live" })).toBeVisible()

  await page.goto("/settings")
  await page.getByRole("button", { name: "Sign out" }).click()
  await expect(page.getByRole("button", { name: "Sign in with passkey" })).toBeVisible()

  await page.getByRole("button", { name: "Sign in with passkey" }).click()
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible()
  await page.context().storageState({ path: AUTH })
})

setup("used invite link shows expired", async ({ browser }) => {
  const page = await browser.newPage()
  await page.goto("/invite/not-a-token")
  await expect(page.getByRole("heading", { name: "Invite link expired" })).toBeVisible()
  await page.close()
})
