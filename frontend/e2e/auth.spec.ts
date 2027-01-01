import { expect, test } from "@playwright/test";

import { PASSWORD, registerAndLand, uniqueEmail } from "./helpers";

test("register, land on dashboard, then re-login", async ({ page }) => {
  const email = uniqueEmail();
  await registerAndLand(page, email);

  await page.getByRole("button", { name: /E2E Operator/ }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await page.waitForURL("**/login");

  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL("**/dashboard");
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
});

test("wrong password shows an error and does not authenticate", async ({ page }) => {
  const email = uniqueEmail();
  await registerAndLand(page, email);

  await page.getByRole("button", { name: /E2E Operator/ }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await page.waitForURL("**/login");

  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill("the-wrong-password-123");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(
    page.getByRole("alert").filter({ hasText: /invalid email or password/i }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("unauthenticated dashboard redirects to login", async ({ page }) => {
  await page.goto("/dashboard");
  await page.waitForURL("**/login");
});