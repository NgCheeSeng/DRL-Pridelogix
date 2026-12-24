import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const shotDir = process.env.PRIDELOGIX_SCREENSHOTS || path.resolve(here, "../../../results/ui-verification");
fs.mkdirSync(shotDir, { recursive: true });

async function attachOfflineAndErrorGuards(page: Page) {
  const consoleErrors: string[] = [];
  const externalUrls: string[] = [];
  const failedAssets: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    consoleErrors.push(err.message);
  });
  page.on("requestfailed", (req) => {
    if (!req.url().includes("127.0.0.1")) return;
    failedAssets.push(`${req.method()} ${req.url()} (${req.failure()?.errorText ?? "failed"})`);
  });

  // Block any non-loopback network traffic to prove strict offline operation
  await page.route("**/*", (route) => {
    const url = route.request().url();
    const { protocol, hostname } = new URL(url);
    if (protocol === "data:" || (protocol === "http:" && ["127.0.0.1", "localhost"].includes(hostname))) {
      return route.continue();
    }
    externalUrls.push(url);
    return route.abort();
  });

  return { consoleErrors, externalUrls, failedAssets };
}

test.describe("PrideLogix Stage 5 E2E offline workflow", () => {
  test("two-tab live booking sync, roster shortage propagation, two-stage completion, customer match & narrow viewport", async ({
    browser,
    baseURL,
  }) => {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 820 } });
    const managerPage = await ctx.newPage();
    const bookingPage = await ctx.newPage();

    const mGuard = await attachOfflineAndErrorGuards(managerPage);
    const bGuard = await attachOfflineAndErrorGuards(bookingPage);

    // 1. Open Manager workspace (/) and New booking (/booking) in two tabs
    await managerPage.goto(`${baseURL}/`);
    await bookingPage.goto(`${baseURL}/booking`);

    await expect(managerPage.getByRole("heading", { name: /Inbound operations workspace/i })).toBeVisible();
    await expect(bookingPage.getByRole("heading", { name: /Book inbound unloading/i })).toBeVisible();

    // Verify outbound loading is disabled on New booking
    await expect(bookingPage.getByRole("button", { name: /Loading from Pridelogix/i })).toBeDisabled();

    // 2. Customer selects Loose + 20 ft container and picks tomorrow (2026-12-22)
    await bookingPage.getByRole("button", { name: /^Loose/i }).click();
    await bookingPage.getByRole("button", { name: /^20 ft container/i }).click();

    const dec22 = bookingPage.locator('button.cal-cell[data-date="2026-12-22"]');
    const dec25 = bookingPage.locator('button.cal-cell[data-date="2026-12-25"]');
    await expect(dec22).toBeEnabled();
    await expect(dec25).toBeDisabled();
    await expect(dec25).toContainText("Closed");

    // Check year-end rollover to January 2027 works cleanly, then return to December 2026
    await bookingPage.getByRole("button", { name: /Next month/i }).click();
    await expect(bookingPage.getByText("January 2027")).toBeVisible();
    await expect(bookingPage.locator('button.cal-cell[data-date="2027-01-03"]')).toBeDisabled(); // Sunday closed
    await bookingPage.getByRole("button", { name: /Previous month/i }).click();
    await expect(bookingPage.getByText("December 2026")).toBeVisible();

    await dec22.click();
    await bookingPage.screenshot({ path: path.join(shotDir, "desktop-booking.png"), fullPage: true });

    // Fill booking details with ambiguous client name "ABC Trading"
    await bookingPage.getByLabel(/^Inbound order reference/i).fill("OMS-E2E-101");
    await bookingPage.getByLabel(/Client \(cargo owner\)/i).fill("ABC Trading");
    await bookingPage.getByLabel(/OMS declaration/i).check();
    await bookingPage.getByLabel(/Contact phone/i).fill("+6012-8877665");
    await bookingPage.getByLabel(/Confirmation email/i).fill("ops@abctrading.my");
    await bookingPage.getByLabel(/Estimated quantity/i).fill("1200");

    // Manager switches view to 2026-12-22 BEFORE customer submits (side-effect free)
    await managerPage.getByLabel(/Select service date/i).fill("2026-12-22");
    await expect(managerPage.getByRole("heading", { name: /Shift work — 2026-12-22/i })).toBeVisible();

    // Measure the entire click-to-visibility interval, including the booking transaction.
    const t0 = Date.now();
    await bookingPage.getByRole("button", { name: /Confirm inbound booking/i }).click();
    await expect(bookingPage.getByText(/Inbound booking confirmed/i)).toBeVisible();
    await expect(bookingPage.getByText("OMS-E2E-101", { exact: true })).toBeVisible();

    // Manager tab sees OMS-E2E-101 automatically WITHOUT manual refresh!
    await expect(managerPage.getByText("OMS-E2E-101", { exact: true })).toBeVisible({ timeout: 4000 });
    const syncMs = Date.now() - t0;
    console.log(`[E2E] Booking click to manager visibility: ${syncMs} ms`);
    const newOrder = managerPage.locator("article.order-card").filter({ hasText: "OMS-E2E-101" });
    await expect(newOrder).toContainText("Roster estimate · MYT");
    await expect(newOrder).toContainText("Check and put away");
    await bookingPage.screenshot({ path: path.join(shotDir, "desktop-booking-confirmed.png"), fullPage: true });
    await managerPage.screenshot({ path: path.join(shotDir, "desktop-manager-shift.png"), fullPage: true });

    // 3. Manager sets zero-worker roster override on 2026-12-24 -> Customer calendar updates to Full automatically!
    await bookingPage.getByRole("button", { name: /Book another inbound delivery/i }).click();
    const dec24Btn = bookingPage.locator('button.cal-cell[data-date="2026-12-24"]');
    await expect(dec24Btn).toBeEnabled();

    await managerPage.getByRole("tab", { name: /Edit roster/i }).click();
    await managerPage.getByLabel(/Select service date/i).fill("2026-12-24");
    await managerPage.getByLabel(/Workers available on 2026-12-24/i).fill("0");
    await managerPage.getByLabel(/^Reason$/i).fill("Emergency stocktake shortage");
    await managerPage.getByRole("button", { name: /Save date override/i }).click();
    await expect(managerPage.getByText(/Saved override \(0 workers\)/i)).toBeVisible();

    // Customer tab automatically updates 2026-12-24 to Full and disables it!
    await expect(dec24Btn).toBeDisabled({ timeout: 4000 });
    await expect(dec24Btn).toContainText("Full");

    // 4. Manager exercises two-stage container completion on today (2026-12-21) using ONLY the 4 order actions
    await managerPage.getByRole("tab", { name: /Shift work/i }).click();
    await managerPage.getByLabel(/Select service date/i).fill("2026-12-21");
    await expect(managerPage.getByRole("heading", { name: /Shift work — 2026-12-21/i })).toBeVisible();

    const order = managerPage.locator("article.order-card").filter({ hasText: "E2E-GATE-21" });
    await order.getByRole("button", { name: /^Arrived$/i }).click();
    await expect(managerPage.getByText(/Recorded gate arrival/i)).toBeVisible();
    await order.getByRole("button", { name: /Completed · Unloading/i }).click();
    await managerPage.getByRole("button", { name: /Save milestone/i }).click();
    await expect(managerPage.getByText(/Unloading finished/i)).toBeVisible();
    await order.getByRole("button", { name: /Completed · Stock visible/i }).click();
    await managerPage.getByRole("button", { name: /Save milestone/i }).click();
    await expect(managerPage.getByText(/Stock marked visible/i)).toBeVisible();
    await expect(order.getByText("completed", { exact: true })).toBeVisible();
    await expect(order.getByRole("button")).toHaveCount(0);

    // 5. Advance planning & Customer match review ("ABC Trading") + Local System Status
    // A cold system check includes starting the local inference runtime.
    const systemResponse = managerPage.waitForResponse(
      (response) => new URL(response.url()).pathname === "/api/v1/system/status",
      { timeout: 20_000 },
    );
    await managerPage.getByRole("tab", { name: /Advance planning/i }).click();
    await expect(managerPage.getByRole("heading", { name: /Next seven days staffing outlook/i })).toBeVisible();
    await expect(managerPage.getByRole("heading", { name: /Next month summary/i })).toBeVisible();
    await expect(managerPage.getByText("ABC Trading", { exact: true }).first()).toBeVisible();
    const status = await systemResponse;
    expect(status.status()).toBe(200);
    expect((await status.json()).solver.status).toBe("ready");
    await expect(managerPage.getByText("Coursework study", { exact: true })).toBeVisible();
    await managerPage.getByRole("button", { name: /Link & approve alias/i }).first().click();
    await expect(managerPage.getByText(/Saved customer match review/i)).toBeVisible();
    await managerPage.screenshot({ path: path.join(shotDir, "desktop-planning.png"), fullPage: true });

    // 6. Narrow 390px viewport check (zero horizontal overflow & zero clipped controls)
    await bookingPage.setViewportSize({ width: 390, height: 844 });
    await bookingPage.waitForTimeout(200);
    const bOverflow = await bookingPage.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2);
    expect(bOverflow).toBe(false);
    await bookingPage.screenshot({ path: path.join(shotDir, "mobile-booking-390.png"), fullPage: true });

    await managerPage.setViewportSize({ width: 390, height: 844 });
    await managerPage.waitForTimeout(200);
    const mOverflow = await managerPage.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2);
    expect(mOverflow).toBe(false);
    await managerPage.screenshot({ path: path.join(shotDir, "mobile-manager-390.png"), fullPage: true });

    // 7. Strict offline & zero-error verification
    expect(mGuard.consoleErrors).toEqual([]);
    expect(bGuard.consoleErrors).toEqual([]);
    expect(mGuard.externalUrls).toEqual([]);
    expect(bGuard.externalUrls).toEqual([]);
    expect(mGuard.failedAssets).toEqual([]);
    expect(bGuard.failedAssets).toEqual([]);

    await ctx.close();
  });
});
