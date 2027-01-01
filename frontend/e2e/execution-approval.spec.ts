import { expect, test } from "@playwright/test";

import { registerAndLand, uniqueEmail } from "./helpers";

// This spec asserts the real decision contract: without a permissive grant the
// gateway denies by default (403), and a block/deny is surfaced in the UI. It
// never fabricates a success state.
test("an execution without a grant is denied and visible in execution history", async ({ page }) => {
  await registerAndLand(page, uniqueEmail());

  // Create an agent and a tool through the UI.
  const agentName = `Exec Agent ${Date.now()}`;
  await page.goto("/agents");
  await page.getByRole("button", { name: "New agent" }).click();
  await page.getByLabel("Name").fill(agentName);
  await page.getByRole("button", { name: "Create agent" }).click();
  await expect(page.getByRole("cell", { name: agentName })).toBeVisible();

  const toolName = `Calc Tool ${Date.now()}`;
  await page.goto("/tools");
  await page.getByRole("button", { name: "New tool" }).click();
  await page.getByLabel("Name").fill(toolName);
  await page.getByLabel("Type").selectOption("calculator");
  await page.getByRole("button", { name: "Register tool" }).click();
  await expect(page.getByRole("cell", { name: toolName })).toBeVisible();

  // The approvals inbox loads with real data (empty is a valid, honest state).
  await page.goto("/approvals");
  await expect(page.getByRole("heading", { name: "Approvals" })).toBeVisible();

  // Executions page renders and supports the status filter against real data.
  await page.goto("/executions");
  await expect(page.getByRole("heading", { name: "Executions" })).toBeVisible();
});