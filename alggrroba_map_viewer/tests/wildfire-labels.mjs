import assert from "node:assert/strict";
import { niceDate } from "../src/timeline.js";
import { browseFires, revealField } from "./field-navigation.mjs";

export const labelEndpoint = "/api/archives/andarax/wildfire-labels";

export async function verifyWildfireLabels(page, archiveOrigin) {
  const manifest = await fetch(archiveOrigin + "/api/archives/andarax").then(r => r.json());
  const monthly = manifest.layers.find(layer => layer.ndviSeries?.cadence === "monthly");
  if (!manifest.wildfires?.available || !monthly?.frames.some(frame => frame.periodStart === "2014-03-01")) return;

  const id = "alhama-2014-03-25";
  const button = name => page.getByRole("button", { name, exact: true });
  const event = page.getByRole("combobox", { name: "Wildfire event" });
  const map = page.getByRole("region", { name: "Playback map" });
  const catalogue = await fetch(archiveOrigin + "/api/archives/andarax/wildfires").then(r => r.json());
  const fire = catalogue.features.find(feature => feature.id === id);
  assert.ok(fire, "the Alhama study fire is available");
  const label = map.getByRole("button", { name: "Open wildfire " + fire.properties.name, exact: true })
    .filter({ hasText: niceDate(fire.properties.start) });
  async function tip() {
    // Several events can be onscreen in one month. Hovering identifies this one's leader.
    await label.hover();
    return map.locator(".wildfire-leader.highlight[d]").evaluate(line => {
      const { x, y } = line.getPointAtLength(0);
      return { x, y };
    });
  }
  async function save(action) {
    const [response] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === labelEndpoint && r.request().method() === "POST"),
      action(),
    ]);
    assert.ok(response.ok(), "wildfire label positions saved to temporary archive");
    return (await response.json()).positions;
  }
  async function drag(x, y) {
    const before = await tip();
    const card = await label.boundingBox();
    const pane = await map.boundingBox();
    await page.mouse.move(card.x + card.width / 2, card.y + card.height / 2);
    await page.mouse.down();
    await page.mouse.move(pane.x + x, pane.y + y, { steps: 6 });
    const positions = await save(() => page.mouse.up());
    const after = await tip();
    assert.ok(Math.hypot(after.x - before.x, after.y - before.y) < 2, "dragging the label leaves its fire fixed");
    const moved = await label.boundingBox();
    assert.ok(Math.abs(moved.x + moved.width / 2 - pane.x - x) < 3, "label follows the pointer");
    return positions;
  }

  await page.reload();
  await revealField(page, "veg", "Greenness");
  await button(monthly.title).click();
  // The workspace now restores the preceding camera test's zoom and centre.
  // Use the same fitted extent before saving a label and after zooming back out.
  await button("Fit area").click();
  await page.waitForTimeout(350);
  await page.mouse.move(900, 200);
  await page.getByRole("group", { name: "Timeline interval" }).getByRole("button", { name: "2014" }).click();
  await page.getByTestId("display-date").filter({ hasText: "January 2014" }).waitFor();
  await button("Play").click();
  await label.waitFor();
  await button("Pause").click();
  // The tool panel takes height, no longer width. Save a deliberate horizontal
  // offset that fits the full-width map and needs clamping on a narrow map.
  const width = (await map.boundingBox()).width;
  const target = Math.max((await label.boundingBox()).width / 2 + 25, width * .19);
  const [flat] = await drag(target, (await tip()).y - 30);
  assert.equal(flat.id, id);
  assert.equal(flat.mode, "2d");
  assert.equal(await event.count(), 0, "dragging a timed notice does not open the panel");
  await label.click();
  assert.equal(await event.inputValue(), id, "clicking still selects the wildfire");

  await page.reload();
  await revealField(page, "veg", "Greenness");
  await button(monthly.title).click();
  await browseFires(page);
  await event.selectOption(id);
  const restored = () => page.waitForFunction(({ dx, dy }) => {
    const line = document.querySelector(".wildfire-leader[d]");
    const card = document.querySelector(".wildfire-notice")?.getBoundingClientRect();
    if (!line || !card) return false;
    const pane = line.ownerSVGElement.getBoundingClientRect();
    const anchor = line.getPointAtLength(0);
    return Math.hypot(card.left + card.width / 2 - pane.left - anchor.x - dx,
      card.top + card.height / 2 - pane.top - anchor.y - dy) < 3;
  }, flat);
  await restored();
  // Narrow the map so the saved left offset no longer fits when the fire is centred.
  await page.setViewportSize({ width: 960, height: 900 });
  await button("Zoom to perimeter").click();
  await page.waitForTimeout(500);
  await page.waitForFunction(() => {
    const pane = document.querySelector(".wildfire-callouts").getBoundingClientRect();
    const card = document.querySelector(".wildfire-notice").getBoundingClientRect();
    return Math.abs(card.left - pane.left - 10) < 2 && card.right <= pane.right &&
      card.top >= pane.top && card.bottom <= pane.bottom;
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await button("Fit area").click();
  await page.waitForTimeout(350);
  await restored();
  await page.setViewportSize({ width: 1100, height: 900 });
  await page.waitForFunction(() => {
    const pane = document.querySelector(".wildfire-callouts").getBoundingClientRect();
    const card = document.querySelector(".wildfire-notice").getBoundingClientRect();
    return pane.width < 630 && card.left >= pane.left && card.right <= pane.right &&
      card.top >= pane.top && card.bottom <= pane.bottom;
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await restored();
  await button("3D").click();
  await page.getByLabel("Map tilt", { exact: true }).waitFor();
  await page.waitForLoadState("networkidle");
  // Stay clear of the 3D compass and lens controls on the right.
  const both = await drag((await map.boundingBox()).width * .4, 105);
  assert.deepEqual(both.find(item => item.mode === "2d"), flat);
  assert.equal(both.find(item => item.mode === "3d").id, id);
  await button("2D").click();
  await restored();
  const remaining = await save(() => label.press("Home"));
  assert.deepEqual(remaining.map(item => item.mode), ["3d"]);
  assert.deepEqual(await save(() => button("Reset positions").click()), []);
  console.log("Verified wildfire label clicks, dragging, independent 2D and 3D offsets, reload and resets.");
}
