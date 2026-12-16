import assert from "node:assert/strict";
import { revealField } from "./field-navigation.mjs";

// Called from terrain.mjs with the clear NDVI overview already on screen.
export async function verifyOsmOverlay(page, status) {
  const button = name => page.getByRole("button", { name, exact: true });
  const slider = name => page.getByRole("slider", { name, exact: true });
  await revealField(page, "refs");
  const detail = page.locator(".field-inspector");
  const topo = button("Inspect IGN topography · 1:25,000");
  if (await topo.count()) {
    await topo.click();
    await slider("IGN topography · 1:25,000 opacity").waitFor();
    assert.equal(await detail.getByText("Village cores only", { exact: true }).count(), 0);
    await button("Close layer details").click();
  }
  if (!status.osm?.studyOverlay) return;

  const overlay = page.locator(".field-library").getByRole("switch", { name: "OpenStreetMap", exact: true });
  const context = page.getByRole("checkbox", { name: "Show surrounding map" });
  const option = name => detail.getByRole("checkbox", { name, exact: true });
  const opacity = slider("OpenStreetMap opacity");
  const date = page.getByTestId("display-date");
  const before = await date.textContent();
  assert.equal(await context.isChecked(), false);
  assert.equal(await overlay.isChecked(), false);
  await overlay.check();
  await opacity.waitFor();
  assert.equal(await opacity.inputValue(), "100");
  const defaults = ["Village names", "Watercourses"];
  const extras = ["Settlement outlines", "Roads", "Local streets", "Paths and tracks"];
  for (const name of [...defaults, ...extras]) {
    assert.equal(await option(name).isChecked(), defaults.includes(name), name);
  }

  // Read only the WebGL canvas. Wait out symbol placement and opacity fades
  // so a transient tile or a popup moving across the map cannot pass a check.
  async function rendered() {
    await page.waitForFunction(async () => {
      const first = window.landscape();
      await new Promise(resolve => setTimeout(resolve, 400));
      return window.hasImagery(first) && window.difference(first, window.landscape()) < 0.01;
    });
    return page.evaluate(() => window.landscape());
  }
  await opacity.fill("0");
  await page.waitForLoadState("networkidle");
  const bare = await rendered();
  await opacity.fill("100");
  await page.waitForFunction(base => window.difference(base, window.landscape()) > 0.05, bare);
  const both = await rendered();
  for (const name of defaults) {
    await option(name).uncheck();
    const single = await rendered();
    const [remaining, removed] = await page.evaluate(([base, full, part]) =>
      [window.difference(base, part), window.difference(full, part)], [bare, both, single]);
    assert.ok(remaining > 0.02 && removed > 0.02, name + " changes the map independently");
    await option(name).check();
  }
  for (const name of extras) await option(name).check();
  for (const name of extras) await option(name).uncheck();
  assert.equal(await context.isChecked(), false);
  assert.equal(await date.textContent(), before);
  await overlay.uncheck();
  // Keep the canvas dimensions unchanged for this pixel comparison.
  await page.mouse.move(1100, 220);
  await page.waitForFunction(base => window.difference(base, window.landscape()) < 0.1, bare);
  console.log("Verified the independent OpenStreetMap overlay, village labels, watercourses and opacity.");
}
