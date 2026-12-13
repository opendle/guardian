// Design review shots: `make screenshots` writes them to out/screenshots/.
import { join } from "node:path";
import type { Page } from "@playwright/test";
import { expect, test, restriction, waitGuard } from "./harness";

test.skip(!process.env.SCREENSHOTS, "set SCREENSHOTS=1 (make screenshots)");

const DIR = join(import.meta.dirname, "../../out/screenshots");
const shot = (page: Page, name: string) => page.screenshot({ path: join(DIR, `${name}.png`) });

for (const scheme of ["light", "dark"] as const) {
  test(`overlay and block page, ${scheme}`, async ({ app, context, origin }) => {
    test.setTimeout(90_000);
    const page = await context.newPage();
    await page.emulateMedia({ colorScheme: scheme });

    await page.goto(
      origin("www.youtube.test") + "/challenge?title=I%20Spent%2050%20Hours%20Buried%20Alive%20-%20YouTube",
    );
    await restriction(page);
    await page.waitForTimeout(700);
    await shot(page, `challenge-${scheme}`);
    await page.setViewportSize({ width: 390, height: 760 });
    await page.waitForTimeout(300);
    await shot(page, `challenge-mobile-${scheme}`);
    await page.setViewportSize({ width: 1100, height: 720 });

    app.override = (url) => (url.includes("/slow") ? { verdict: "none" } : undefined);
    await page.goto(origin("news.test") + "/slow?title=Science%20News");
    await waitGuard(page, false);
    await page.waitForTimeout(500);
    await shot(page, `pending-${scheme}`);
    app.override = null;

    await page.goto(origin("www.roblox.test") + "/block?title=Roblox%20-%20Play%20Together");
    const guard = await restriction(page);
    await expect(guard.getByRole("heading", { name: "This page is blocked" })).toBeVisible();
    await page.waitForTimeout(600);
    await shot(page, `block-${scheme}`);
    await guard.getByRole("button", { name: "Ask a parent" }).click();
    await guard.getByPlaceholder("Add a message").fill("Can I play with Tom for 30 min?");
    await page.waitForTimeout(300);
    await shot(page, `block-compose-${scheme}`);
    await guard.getByRole("button", { name: "Send" }).click();
    await expect(guard.getByText("Waiting for a parent")).toBeVisible();
    await page.waitForTimeout(400);
    await shot(page, `block-waiting-${scheme}`);
    app.push({ type: "request_resolved", request_id: app.requestIds.at(-1)!, status: "denied" });
    await expect(guard.getByText("A parent said no")).toBeVisible();
    await page.waitForTimeout(400);
    await shot(page, `block-denied-${scheme}`);

    await page.goto(origin("a.test") + "/home?title=Minecraft%20Wiki");
    await page.waitForTimeout(500);
    await app.stop();
    await waitGuard(page, true, 25_000);
    await page.waitForTimeout(500);
    await shot(page, `offline-${scheme}`);
  });
}
