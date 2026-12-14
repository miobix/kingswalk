import { readFileSync, readdirSync } from "node:fs";
import { expect, test } from "@playwright/test";

type Scenario = { kind: string; alarms: { public_id: string }[]; default: string[]; events?: { t: number }[] };
const scenarios: Scenario[] = readdirSync("dist-demo/demo")
  .filter((f) => !["index.json", "plant.json"].includes(f))
  .map((f) => JSON.parse(readFileSync(`dist-demo/demo/${f}`, "utf-8")));
const all = scenarios.flatMap((s) => s.alarms.map((a) => a.public_id));
const dflt = scenarios.flatMap((s) => s.default);
const end = Math.floor(Math.max(...scenarios.flatMap((s) => (s.events ?? []).map((e) => e.t))));
const mmss = `${Math.floor(end / 60)}:${String(end % 60).padStart(2, "0")}`;
type Detail = { triage: { path: string; explanation?: string }[] };
const explained = scenarios.flatMap((s) => Object.entries((s as unknown as { details: Record<string, Detail> }).details))
  .find(([, d]) => d.triage.some((t) => t.path === "llm" && /XM(EAS|V)\(\d+\)/.test(t.explanation ?? "")))![0];

test("every alarm opens with all its recorded keys", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));
  for (const [query, ids] of [["", dflt], ["?all=1", all]] as const) {
    expect(ids.length).toBeGreaterThan(0);
    for (const id of ids) {
      await page.goto(`./#/alarm/${encodeURIComponent(id)}${query}`);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expect(page.getByText(/Loading the (alarm|trends)\./)).toHaveCount(0);
      await page.waitForLoadState("networkidle");
      expect(errors, `${id} ${query}`).toEqual([]);
      await expect(page.locator(".legend").first(), `${id}: raw graph id in the legend`).not.toContainText(/CTRL/i);
    }
  }
});

test("the flood clock runs, pauses and restarts", async ({ page }) => {
  await page.goto("./#/?v=flood");
  const clock = page.getByText(/^Flood time /);
  await expect(clock).toHaveText(new RegExp(`^Flood time \\d+:\\d\\d of ${mmss}$`));
  const first = (await clock.textContent())!;
  await expect(clock).not.toHaveText(first);
  await page.getByRole("button", { name: "Pause" }).click();
  const frozen = await clock.textContent();
  await page.waitForTimeout(1000);
  await expect(clock).toHaveText(frozen!);
  await page.getByRole("button", { name: "Restart" }).click();
  await expect(clock).toHaveText(/^Flood time 0:0[0-5] of/);
});

test("the replay reaches its end and Play starts it again; the counter never claims a cap", async ({ page }) => {
  await page.goto("./#/?all=1");
  await page.getByRole("combobox", { name: "Speed" }).selectOption("60");
  const clock = page.getByText(/^Flood time /), counter = page.locator(".counts span").first();
  const seen = new Set<string>();
  while (!(await clock.textContent())!.startsWith(`Flood time ${mmss} `)) {
    seen.add((await counter.textContent())!);
    await page.waitForTimeout(100);
  }
  expect([...seen].filter((s) => s.startsWith("Newest"))).toEqual([]);
  await expect(counter).toHaveText(`${all.length} open alarms`);
  await page.getByRole("button", { name: "Play" }).click();
  await expect(clock).toHaveText(/^Flood time 0:\d\d of/);
});

test("a signal marker in an explanation keeps the alarm open and the language", async ({ page }) => {
  await page.goto(`./#/alarm/${explained}?all=1&l=ko`);
  await page.locator("a.m").first().click();
  await expect(page.locator("h1")).toBeVisible();
  expect(new URL(page.url()).hash).toBe(`#/alarm/${explained}?all=1&l=ko`);
  await expect(page.locator("html")).toHaveAttribute("lang", "ko");
  await page.goto("./#/");
  await expect(page.getByRole("link", { name: "Read about the plant" })).toHaveAttribute("href", "#/about");
});

test("the Korean toggle translates the page and sticks in the address", async ({ page }) => {
  await page.goto("./#/");
  await page.getByRole("button", { name: "한국어" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "ko");
  await expect(page.getByRole("region", { name: "녹화 데모" })).toBeVisible();
  expect(page.url()).toContain("l=ko");
  await page.getByRole("button", { name: "English" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
});
