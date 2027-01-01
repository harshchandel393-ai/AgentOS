import { expect, test } from "@playwright/test";

import { registerAndLand, uniqueEmail } from "./helpers";

test("create an agent and a tool, then observe them in the registry", async ({ page }) => {
  await registerAndLand(page, uniqueEmail());

  const agentName = `Research Agent ${Date.now()}`;
  await page.goto("/agents");
  await page.getByRole("button", { name: "New agent" }).click();
  await page.getByLabel("Name").fill(agentName);
  await page.getByLabel("Type").selectOption("research");
  await page.getByRole("button", { name: "Create agent" }).click();
  await expect(page.getByRole("cell", { name: agentName })).toBeVisible();

  const toolName = `HTTP Tool ${Date.now()}`;
  await page.goto("/tools");
  await page.getByRole("button", { name: "New tool" }).click();
  await page.getByLabel("Name").fill(toolName);
  await page.getByLabel("Type").selectOption("http");
  await page.getByRole("button", { name: "Register tool" }).click();
  await expect(page.getByRole("cell", { name: toolName })).toBeVisible();
});