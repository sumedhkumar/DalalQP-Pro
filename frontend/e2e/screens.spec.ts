// Screenshots of every screen into screenshots/. Run with:  SHOTS=1 npx playwright test screens
import { expect, test, type Page } from "@playwright/test";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { App, nextSetup, passEntry, ROOT, state, step, until, watch } from "./app";

test.skip(!process.env.SHOTS, "screenshots are taken on demand");

const SIZES = [[1920, 1080], [1366, 768], [390, 844]] as const;
const notes: string[] = [];

/** Sideways overflow and text smaller than 14px. */
async function audit(page: Page, name: string) {
  const found = await page.evaluate(() => {
    const out: string[] = [];
    const width = document.documentElement.clientWidth;
    if (document.documentElement.scrollWidth > width + 1) out.push(`page scrolls sideways by ${document.documentElement.scrollWidth - width}px`);
    const small = new Set<string>();
    for (const el of document.querySelectorAll<HTMLElement>("body *")) {
      const text = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent!.trim()).join(" ").trim();
      if (!text || !el.offsetParent) continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (size < 13.9) small.add(`${size.toFixed(1)}px "${text.slice(0, 30)}"`);
    }
    if (small.size) out.push(`small text: ${[...small].slice(0, 8).join(", ")}`);
    return out;
  });
  for (const f of found) notes.push(`${name}: ${f}`);
}

test("every screen at three sizes", async ({ browser }) => {
  test.setTimeout(900_000);
  const app = new App();
  await app.start();
  try {
    for (const [width, height] of SIZES) {
      const context = await browser.newContext({ viewport: { width, height }, hasTouch: width < 500 });
      const page = await context.newPage();
      const problems = watch(page);
      const shot = async (name: string) => {
        await page.waitForTimeout(900);
        await page.screenshot({ path: path.join(ROOT, "screenshots", `${name}-${width}x${height}.png`) });
        await audit(page, `${name} ${width}`);
      };
      const go = async (route: string) => {
        await page.evaluate((r) => {
          history.pushState({}, "", r);
          dispatchEvent(new PopStateEvent("popstate"));
        }, route);
      };
      await page.goto(app.url);
      const first = width === 1920;
      if (first) {
        await expect(page.getByTestId("opening")).toBeVisible();
        await page.waitForTimeout(2500);
        await shot("01-opening");
        // on a busy computer it may have ended by itself already
        await page.getByRole("button", { name: "Skip opening" }).click({ timeout: 1500 }).catch(() => {});
        await expect(page.getByRole("heading", { name: "Members’ Entry" })).toBeVisible();
        await shot("02-support-counter");
        await passEntry(page);
        await shot("03-tour");
        await page.getByRole("button", { name: "Skip tour" }).click();
        await until(page, (s) => !s.booting && s.universes.NIFTY50.ready);
        const day = (await state(page)).replay.sessions[1];
        await page.getByLabel("Replay date").selectOption(day);
        await until(page, (s) => s.replay.date === day);
        // make some history so the books are not empty
        for (let i = 0; i < 3; i++) {
          const made = await nextSetup(page);
          if (made.state === "PENDING") await page.locator('[data-testid="slip"][data-state="PENDING"]').first().getByRole("button", { name: "Approve" }).click();
          for (let j = 0; j < 40 && (await state(page)).trades.length; j++) await step(page);
        }
        await nextSetup(page);
      } else {
        // the intro is remembered on the server, so replay it from Settings
        await expect(page.getByTestId("river")).toBeVisible();
        await go("/settings");
        await page.getByRole("button", { name: "Replay the opening" }).click();
        await page.waitForTimeout(2500);
        await shot("01-opening");
        await page.keyboard.press("Escape");
        await page.getByRole("button", { name: "Take the tour" }).click();
        await shot("03-tour");
        await page.getByRole("button", { name: "Skip tour" }).click();
      }
      await go("/");
      await page.waitForTimeout(2500);
      await shot("04-ring");
      for (const [route, name] of [["/chart", "05-chart-room"], ["/slips", "06-slips"], ["/khata", "07-khata"], ["/records", "08-record-room"], ["/trunk", "09-trunk-call"], ["/settings", "10-settings"], ["/market", "11-strategy-market"]]) {
        await go(route);
        await page.waitForTimeout(route === "/chart" ? 4000 : 500); // the chart marks are drawn in one by one
        if (route === "/records" && first) {
          await page.getByRole("button", { name: "Run backtest" }).click();
          await expect(page.getByTestId("backtest-result")).toBeVisible({ timeout: 300_000 });
          writeFileSync(path.join(ROOT, "screenshots", "backtest.json"), JSON.stringify(await page.evaluate(async () => (await fetch("/api/backtest")).json()), null, 1));
        }
        if (route === "/market" && first) {
          await page.getByTestId("strategy-momentum").getByRole("button", { name: "Test on last 5 sessions" }).click();
          await expect(page.getByTestId("result-momentum")).toBeVisible({ timeout: 300_000 });
        }
        await shot(name);
      }
      if (first) {
        // the Ring while the demo strategy is trading
        await go("/market");
        await page.getByTestId("strategy-momentum").getByRole("button", { name: "Use this strategy" }).click();
        for (let i = 0; i < 4; i++) await step(page);
      }
      await go("/");
      await page.waitForTimeout(1500);
      await shot("12-ring-demo");
      expect(problems).toEqual([]);
      await context.close();
    }
    writeFileSync(path.join(ROOT, "screenshots", "audit.txt"), notes.join("\n"));
  } finally {
    app.stop();
  }
});
