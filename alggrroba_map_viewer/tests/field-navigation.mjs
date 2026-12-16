// Open the real library controls without depending on saved expansion state.
export async function revealField(page, id, group) {
  const sidebar = page.locator(".field-library");
  const all = sidebar.getByRole("button", { name: "All layers", exact: true });
  if (await all.getAttribute("aria-pressed") !== "true") await all.click();
  const field = sidebar.locator('.library-field[data-field="' + id + '"]');
  async function expand(button) {
    if (await button.getAttribute("aria-expanded") === "false") await button.click();
  }
  await expand(field.locator(".field-title"));
  if (group) await expand(field.getByRole("button", { name: group, exact: true }));
}

export async function browseFires(page) {
  await revealField(page, "risk", "Wildfires");
  await page.locator('.field-row[data-layer-id="study"] .layer-button').click();
  await page.locator(".field-inspector").getByRole("button", { name: "Browse fires", exact: true }).click();
}
