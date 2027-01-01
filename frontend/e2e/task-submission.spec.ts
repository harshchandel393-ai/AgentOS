import { expect, test } from "@playwright/test";

import { registerAndLand, uniqueEmail } from "./helpers";

// Submits a real task to the runtime. With a configured AI provider the task
// may succeed or await approval; without one it fails with a provider error
// code. In every case the UI must show the real, persisted task state — never a
// fabricated success.
test("submitting a task surfaces its real backend state", async ({ page }) => {
  await registerAndLand(page, uniqueEmail());

  const agentName = `Chat Agent ${Date.now()}`;
  await page.goto("/agents");
  await page.getByRole("button", { name: "New agent" }).click();
  await page.getByLabel("Name").fill(agentName);
  await page.getByRole("button", { name: "Create agent" }).click();
  await expect(page.getByRole("cell", { name: agentName })).toBeVisible();

  await page.goto("/chat");
  const agentSelect = page.getByLabel("Agent");
  const agentOptionValue = await agentSelect
    .locator("option", { hasText: agentName })
    .getAttribute("value");
  await agentSelect.selectOption(agentOptionValue ?? "");
  await page.getByRole("button", { name: "New conversation" }).click();

  await page.getByPlaceholder(/Describe the task/).fill("What is 2 + 2?");
  await page.getByRole("button", { name: "Send" }).click();

  // A task status banner must appear reflecting a real persisted status.
  await expect(
    page.getByText(/\d+ iter/),
    "task status banner should render a real status",
  ).toBeVisible({ timeout: 30_000 });
});