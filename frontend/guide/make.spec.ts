import { expect, test, type Locator, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { API, python } from "../e2e/env";
import { courtFile } from "../guide.config";

const out = mkdtempSync(path.join(tmpdir(), "vidhi-guide-"));
const day = (n: number) => new Date(Date.now() + n * 86_400_000).toISOString().slice(0, 10);

const W = 1200;
const SIDE = 216; // the navigation, left out of pictures of one part of a page
test.use({ viewport: { width: W, height: 760 }, deviceScaleFactor: 1.4, colorScheme: "light" });

test("make the guide", async ({ page, browser }) => {
  const python_ = python.includes("/") || python.includes("\\") ? path.resolve("../backend", python) : python;
  /** A picture from the top of the page, or of the part around some elements. */
  async function shot(name: string, height = 640, from?: Locator) {
    await page.evaluate(() => window.scrollTo(0, 0));
    const box = from ? await from.boundingBox() : null;
    const total = await page.evaluate(() => document.documentElement.scrollHeight);
    const y = box ? Math.max(0, box.y - 14) : 0;
    await page.screenshot({ path: path.join(out, `${name}.png`), fullPage: true, clip: { x: from ? SIDE : 0, y, width: from ? W - SIDE : W, height: Math.min(height, total - y) } });
  }
  const tab = (p: Page, name: string) => p.locator(".tabs").getByRole("button", { name, exact: true }).click();

  await page.goto("/login");
  await page.getByRole("button", { name: "New chambers? Create a workspace" }).click();
  await page.locator(".panel").screenshot({ path: path.join(out, "register.png") });

  execFileSync(python_, ["scripts/seed_demo.py", "--api", `${API}/api`], { cwd: "../backend" });
  writeFileSync(courtFile, JSON.stringify({
    generated_at: new Date().toISOString(),
    cases: [{ court: "District Judge (Commercial), Saket", case_number: "CS (COMM) 4521/2024", next_date: day(40), purpose: "Arguments", status: "Pending", orders: [{ date: day(-3), title: "Order sheet" }] }],
  }));
  await page.goto("/login");
  await page.locator('input[type="email"]').fill("demo@vidhi-demo.in");
  await page.locator('input[type="password"]').fill("vidhi-demo-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  const matter = page.getByRole("link", { name: /Meridian Textiles/ });
  await expect(matter).toBeVisible();
  await page.getByRole("button", { name: "New matter" }).click();
  await shot("matters", 760);
  await matter.click();

  await expect(page.getByText("ready", { exact: true })).toHaveCount(2, { timeout: 60_000 });
  await shot("documents");
  // As the guide says: the rules take the sample plaint for a contract, and without AI facts are read only from pleadings and letters.
  await page.getByRole("row", { name: /plaint_sample/ }).getByRole("combobox").selectOption("plaint_or_petition");
  await expect(page.getByText("confirmed by user")).toBeVisible();
  await page.getByRole("link", { name: "plaint_sample.pdf" }).click();
  await expect(page.getByText(/Supply Agreement dated/).first()).toBeVisible();
  await page.goBack();

  await tab(page, "Ask");
  await page.locator("textarea").fill("When was the second consignment delivered and is that disputed?");
  await page.locator("form").getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("quote found").first()).toBeVisible({ timeout: 30_000 });
  await shot("ask", 780, page.locator("form.panel"));

  await tab(page, "Chronology");
  await page.getByRole("button", { name: "Extract chronology" }).click();
  await expect(page.getByText(/events suggested from/)).toBeVisible({ timeout: 30_000 });
  const approve = page.locator(".event").getByRole("button", { name: "Approve" });
  for (let i = 0; i < 4; i++) {
    const left = await approve.count();
    await approve.first().click();
    await expect(approve).toHaveCount(left - 1);
  }
  await shot("chronology", 760, page.locator(".tabs"));

  await tab(page, "Evidence");
  await page.getByRole("button", { name: "Find facts" }).click();
  const facts = page.getByTestId("fact");
  await expect(facts.first()).toBeVisible({ timeout: 30_000 });
  for (let i = 0; i < 5; i++) {
    const todo = facts.getByRole("button", { name: "Approve" });
    const left = await todo.count();
    if (!left) break;
    await todo.first().click();
    await expect(todo).toHaveCount(left - 1);
  }
  await shot("evidence", 700, page.locator(".tabs"));

  await tab(page, "Assistant");
  await page.locator("#request").fill("Extract the facts and the evidence, and draft a legal notice");
  await page.getByRole("button", { name: "Propose steps" }).click();
  await expect(page.getByTestId("step").first()).toBeVisible({ timeout: 30_000 });
  await shot("assistant", 760, page.locator(".tabs"));

  await tab(page, "Drafting");
  await page.getByLabel("You act for").selectOption("claimant");
  await shot("drafting", 700, page.locator(".tabs"));
  await page.getByRole("button", { name: "Write draft" }).click();
  await expect(page.getByTestId("issues")).toBeVisible({ timeout: 30_000 });
  await shot("draft", 820);
  await page.goBack();

  await tab(page, "Overview & sharing");
  await shot("overview", 700, page.locator(".tabs"));

  await tab(page, "Diary");
  await page.getByRole("button", { name: "Check this matter" }).click();
  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.getByText(/shows next date/)).toBeVisible();
  await expect(page.getByText(/^To review \(/)).toBeVisible();
  await shot("diary", 760, page.locator(".tabs"));

  await page.goto("/board");
  await expect(page.getByText("Completion of pleadings (sample)")).toBeVisible();
  await page.getByRole("combobox").last().selectOption("90");
  await shot("today", 620);

  // The guide itself. Pictures are read from the temporary folder.
  const html = readFileSync("guide/guide.html", "utf8").replaceAll("{{version}}", new Date().toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" }));
  const file = path.join(out, "guide.html");
  writeFileSync(file, html);
  const printer = await (await browser.newContext()).newPage();
  await printer.goto(pathToFileURL(file).href);
  const broken = await printer.evaluate(() => [...document.images].filter((i) => !i.naturalWidth).map((i) => i.src));
  expect(broken).toEqual([]);
  await printer.pdf({
    path: "../docs/Vidhi-User-Guide.pdf", format: "A4", printBackground: true, displayHeaderFooter: true, outline: true, tagged: true,
    margin: { top: "18mm", bottom: "18mm", left: "18mm", right: "18mm" }, headerTemplate: "<span></span>",
    footerTemplate: '<div style="font:8px Segoe UI,Arial,sans-serif;color:#667;width:100%;padding:0 18mm;display:flex;justify-content:space-between"><span>Vidhi user guide</span><span class="pageNumber"></span></div>',
  });
  console.log("pictures in", out);
});
