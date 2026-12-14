import assert from "node:assert/strict";

export async function verifyGlossary(browser, origin, folder) {
  const archive = await fetch(origin + "/api/archives/andarax");
  if (!archive.ok) return;
  const { layerCatalog } = await archive.json();
  const hls = layerCatalog.find(item => item.id === "ndvi-3day-hls");
  if (!hls) return;
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(10_000);
  const external = [];
  const failures = [];
  page.on("pageerror", error => failures.push(error.message));
  await page.route("**/*", route => {
    const url = route.request().url();
    if (url.startsWith(origin + "/") || !url.startsWith("http")) return route.continue();
    external.push(url);
    return route.abort();
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const link = (parent, name) => parent.getByRole("link", { name, exact: true }).first();
  const tip = page.getByRole("tooltip");
  try {
    await page.goto(origin + "/?area=andarax");
    await page.locator(".eco-details summary").click();
    const layer = button(hls.title);
    const previous = await layer.getAttribute("aria-pressed");
    await layer.locator("abbr").filter({ hasText: /^HLS$/ }).first().hover();
    const definition = page.getByRole("definition").filter({ hasText: "Harmonized Landsat and Sentinel-2" });
    await definition.waitFor();
    await definition.getByRole("link").hover();
    assert.equal(await layer.getAttribute("aria-pressed"), previous);
    await page.mouse.move(1200, 400);
    await definition.waitFor({ state: "hidden" });
    await button("Pin " + hls.title + " details").click();
    const panel = page.locator(".layer-status-card");
    await panel.locator(".layer-processing summary").click();
    const lp = link(panel.locator(".layer-processing"), "LP DAAC");
    await lp.hover();
    await tip.filter({ hasText: "Land Processes Distributed Active Archive Center" }).waitFor();
    assert.equal(await lp.getAttribute("target"), "_blank");
    assert.match(await lp.getAttribute("href"), /earthdata\.nasa\.gov\/centers\/lp-daac/);
    await page.screenshot({ path: folder + "/glossary-layer.png" });
    await page.mouse.move(1200, 400);
    await tip.waitFor({ state: "hidden" });
    await page.keyboard.press("Tab");
    await lp.focus();
    await tip.waitFor();
    await lp.press("Escape");
    await tip.waitFor({ state: "hidden" });
    assert.ok(await panel.isVisible(), "dismiss the definition before the pinned card");
    await panel.getByRole("button", { name: "Open import status" }).click();
    const card = page.locator('.import-card[data-import-job="hls"]');
    await link(card, "HLS").hover();
    await tip.filter({ hasText: "Harmonized Landsat and Sentinel-2" }).waitFor();
    await page.screenshot({ path: folder + "/glossary-import.png" });
    assert.equal(await page.locator("button a, a a, summary a, select a").count(), 0);
    assert.deepEqual(external, [], "hover and focus never request external documentation");
    assert.deepEqual(failures, []);
  } finally {
    await page.close();
  }

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  mobile.setDefaultTimeout(10_000);
  try {
    await mobile.goto(origin + "/?area=andarax");
    await mobile.locator(".eco-details summary").tap();
    await mobile.getByRole("button", { name: "Pin " + hls.title + " details", exact: true }).tap();
    const label = link(mobile.locator(".layer-card-heading"), "NDVI");
    await label.tap();
    const bubble = mobile.getByRole("tooltip");
    await bubble.filter({ hasText: "Normalized Difference Vegetation Index" }).waitFor();
    const box = await bubble.boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= 390 && box.y >= 0 && box.y + box.height <= 844);
    await mobile.getByRole("button", { name: "Close layer details" }).tap();
    await bubble.waitFor({ state: "hidden" });
  } finally {
    await mobile.close();
  }
  console.log("Verified abbreviation links, offline hover and focus, nested controls and touch preview.");
}
