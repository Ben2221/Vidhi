import { expect, test, type Page } from "@playwright/test";
import { pdf } from "./pdf";

const PASSWORD = "browser-test-pass-1";
let n = 0;

async function register(page: Page, firm = "Rao Chambers") {
  const email = `owner${Date.now()}${n++}@rao-chambers.in`;
  await page.goto("/login");
  await page.getByRole("button", { name: "New chambers? Create a workspace" }).click();
  const inputs = page.locator("form input");
  await inputs.nth(0).fill(firm);
  await inputs.nth(1).fill("Asha Rao");
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "Matters" })).toBeVisible();
  return email;
}

async function newMatter(page: Page, title: string) {
  await page.getByRole("button", { name: "New matter" }).click();
  await page.getByPlaceholder("e.g. Acme Traders v. Zenith Supplies").fill(title);
  await page.getByRole("button", { name: "Create matter" }).click();
  await page.getByRole("link", { name: title }).click();
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
}

const tab = (page: Page, name: string) => page.locator(".tabs").getByRole("button", { name, exact: true }).click();

test.beforeEach(({ page }) => {
  page.on("pageerror", (e) => {
    throw e;
  });
});

test("from upload to a list of dates", async ({ page }) => {
  await register(page);
  await newMatter(page, "Acme v. Zenith");
  await tab(page, "Documents");
  await page.locator('input[type="file"]').setInputFiles({
    name: "plaint.pdf",
    mimeType: "application/pdf",
    buffer: pdf([["The plaintiff entered into a supply agreement with the defendant on 12.03.2021."], ["The goods were delivered on 2 June 2021 at the Okhla warehouse."]]),
  });
  await expect(page.getByText("ready", { exact: true })).toBeVisible({ timeout: 30_000 });

  await tab(page, "Ask");
  await page.locator("textarea").fill("When were the goods delivered at the Okhla warehouse?");
  await page.getByRole("button", { name: "Ask", exact: true }).last().click();
  await expect(page.getByText("quote found").first()).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: "plaint.pdf, page 2" }).first().click();
  await expect(page.locator("mark").first()).toBeVisible();
  await page.goBack();

  await tab(page, "Chronology");
  await page.getByRole("button", { name: "Extract chronology" }).click();
  await expect(page.getByText(/events suggested from 1 documents/)).toBeVisible({ timeout: 30_000 });
  const delivery = page.locator(".event", { hasText: "2021-06-02" });
  await delivery.getByRole("button", { name: "Approve" }).click();
  await expect(delivery.getByText("approved")).toBeVisible();

  await tab(page, "Drafting");
  await page.getByRole("button", { name: "Prepare List of Dates" }).click();
  await expect(page.getByText("draft - requires review")).toBeVisible();
  await expect(page.getByRole("cell", { name: /The goods were delivered on 2 June 2021/ })).toBeVisible();
  await expect(page.getByText("supply agreement with the defendant")).toHaveCount(0); // not approved
});

test("invite a colleague, who sees nothing until a matter is shared", async ({ page, browser }) => {
  await register(page);
  await newMatter(page, "Private matter");
  await page.goto("/admin");
  await page.locator(".tabs").getByRole("button", { name: "Team" }).click();
  await page.locator('input[type="email"]').fill(`junior${Date.now()}@rao-chambers.in`);
  await page.getByRole("button", { name: "Invite" }).click();
  const link = await page.locator(".notice .mono").innerText();

  const other = await (await browser.newContext()).newPage();
  await other.goto(link);
  await expect(other.getByRole("heading", { name: "Join Rao Chambers" })).toBeVisible();
  await other.getByLabel("Your name").fill("Vikram");
  await other.getByLabel(/Choose a password/).fill(PASSWORD);
  await other.getByRole("button", { name: "Accept invitation" }).click();
  await expect(other.getByRole("heading", { name: "Matters" })).toBeVisible();
  await expect(other.getByText("Private matter")).toHaveCount(0);
});

test("signing out ends the session on the server", async ({ page }) => {
  await register(page);
  const token = await page.evaluate(() => localStorage.getItem("vidhi.token"));
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/login/);
  await page.evaluate((t) => localStorage.setItem("vidhi.token", t!), token);
  await page.goto("/matters");
  await expect(page).toHaveURL(/login/);
});

test("account page: authenticator set-up starts and sessions are listed", async ({ page }) => {
  await register(page);
  await page.goto("/account");
  await expect(page.getByText("this one")).toBeVisible();
  await page.getByLabel("Your password").fill(PASSWORD);
  await page.getByRole("button", { name: "Set up" }).click();
  await expect(page.getByText(/enter a setup key/)).toBeVisible();
  await page.getByLabel("Code shown by the app").fill("000000");
  await page.getByRole("button", { name: "Confirm code" }).click();
  await expect(page.getByText("That code is not right", { exact: false })).toBeVisible();
});
