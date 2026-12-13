import { expect, test, EXTENSION_ID } from "./harness";

test("chrome:// page: block uses the block page", async ({ app, context }) => {
  app.override = (url) => (url.startsWith("chrome://version") ? { verdict: "block" } : undefined);
  const page = await context.newPage();
  await page.goto("chrome://version");
  await expect(page).toHaveURL(new RegExp(`^chrome-extension://${EXTENSION_ID}/blocked.html#`));
  await expect(page.getByRole("heading", { name: "This page is blocked" })).toBeVisible();
});

test("chrome:// page: challenge uses the block page with Continue", async ({ app, context }) => {
  app.override = (url) =>
    url.startsWith("chrome://version") ? { verdict: "challenge", reason: "Settings are for parents." } : undefined;
  const page = await context.newPage();
  await page.goto("chrome://version");
  await expect(page.getByRole("heading", { name: "Do you want to continue?" })).toBeVisible();
  await expect(page.getByText("Settings are for parents.")).toBeVisible();
  await page.getByRole("button", { name: "Continue" }).click();
  const resp = await app.waitFor("challenge_response");
  expect(resp).toMatchObject({ choice: "continue", subject: { url: "chrome://version/" } });
  // Same decision (same check) is accepted: the page stays.
  await expect(page).toHaveURL("chrome://version/");
  await page.waitForTimeout(1000);
  await expect(page).toHaveURL("chrome://version/");
});

test("an unlock restores a blocked browser page", async ({ app, context }) => {
  app.override = () => ({ verdict: "block" });
  const page = await context.newPage();
  await page.goto("chrome://version");
  await expect(page.getByRole("heading", { name: "This page is blocked" })).toBeVisible();
  app.override = () => ({ verdict: "allow" });
  app.push({ type: "recheck", all: true });
  await expect(page).toHaveURL("chrome://version/");
});
