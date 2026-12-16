import assert from "node:assert/strict";

export async function verifyGlossary(browser, origin, folder) {
  const archive = await fetch(origin + "/api/archives/andarax");
  if (!archive.ok) return;
  const { layerCatalog } = await archive.json();
  const hls = layerCatalog.find(item => item.id === "ndvi-3day-hls");
  if (!hls) return;
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: "block" });
  page.setDefaultTimeout(10_000);
  const external = [];
  const failures = [];
  page.on("pageerror", error => failures.push(error.message));
  const localOnly = route => {
    const url = route.request().url();
    if (!url.startsWith("http")) return route.continue();
    if (url.startsWith(origin + "/") && route.request().method() === "GET") return route.continue();
    if (!url.startsWith(origin + "/")) external.push(url);
    return route.abort();
  };
  await page.route("**/*", localOnly);
  const openLibrary = async view => {
    await view.goto(origin + "/?area=andarax");
    const sidebar = view.locator(".sidebar");
    await sidebar.getByRole("searchbox", { name: "Search layers" }).fill("HLS");
    return sidebar.locator('.field-row[data-layer-id="ndvi-3day-hls"]');
  };
  const link = (parent, name) => parent.getByRole("link", { name, exact: true }).first();
  const tip = page.getByRole("tooltip");
  try {
    const row = await openLibrary(page);
    const layer = row.getByRole("button", { name: hls.title, exact: true });
    const previous = await layer.getAttribute("aria-pressed");
    await layer.locator("abbr").filter({ hasText: /^HLS$/ }).first().hover();
    const definition = page.getByRole("definition").filter({ hasText: "Harmonized Landsat and Sentinel-2" });
    await definition.waitFor();
    await definition.getByRole("link").hover();
    assert.equal(await layer.getAttribute("aria-pressed"), previous);
    await page.mouse.move(1200, 400);
    await definition.waitFor({ state: "hidden" });
    await row.getByRole("button", { name: "Inspect " + hls.title, exact: true }).click();
    const panel = page.locator(".field-inspector");
    await panel.locator(".field-intro h2").filter({ hasText: hls.title }).waitFor();
    await panel.locator(".layer-processing summary").click();
    const lp = link(panel.locator(".layer-processing"), "LP DAAC");
    await lp.hover();
    await tip.filter({ hasText: "Land Processes Distributed Active Archive Center" }).waitFor();
    assert.equal(await lp.getAttribute("target"), "_blank");
    assert.match(await lp.getAttribute("href"), /earthdata\.nasa\.gov\/centers\/lp-daac/);
    if (folder) await page.screenshot({ path: folder + "/glossary-layer.png" });
    await page.mouse.move(1200, 400);
    await tip.waitFor({ state: "hidden" });
    await page.keyboard.press("Tab");
    await lp.focus();
    await tip.waitFor();
    await lp.press("Escape");
    await tip.waitFor({ state: "hidden" });
    assert.ok(await panel.locator(".field-intro").isVisible(), "dismiss the definition before the inspector");
    await panel.getByRole("button", { name: "Open import status" }).click();
    const card = page.locator('.import-card[data-import-job="hls"]');
    await link(card, "HLS").hover();
    await tip.filter({ hasText: "Harmonized Landsat and Sentinel-2" }).waitFor();
    if (folder) await page.screenshot({ path: folder + "/glossary-import.png" });
    assert.equal(await page.locator("button a, a a, summary a, select a").count(), 0);
    assert.deepEqual(external, [], "hover and focus never request external documentation");
    assert.deepEqual(failures, []);
  } finally {
    await page.close();
  }

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, serviceWorkers: "block" });
  await mobile.route("**/*", localOnly);
  mobile.on("pageerror", error => failures.push(error.message));
  mobile.setDefaultTimeout(10_000);
  try {
    const row = await openLibrary(mobile);
    await row.getByRole("button", { name: "Inspect " + hls.title, exact: true }).tap();
    const label = link(mobile.locator(".field-inspector .field-intro h2"), "NDVI");
    await label.tap();
    const bubble = mobile.getByRole("tooltip");
    await bubble.filter({ hasText: "Normalized Difference Vegetation Index" }).waitFor();
    const box = await bubble.boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= 390 && box.y >= 0 && box.y + box.height <= 844);
    await mobile.getByRole("button", { name: "Collapse details", exact: true }).tap();
    await bubble.waitFor({ state: "hidden" });
    await mobile.locator(".field-inspector .field-intro").waitFor({ state: "hidden" });
    assert.deepEqual(external, [], "touch preview never requests external documentation");
    assert.deepEqual(failures, []);
  } finally {
    await mobile.close();
  }
  console.log("Verified abbreviation links, offline hover and focus, nested controls and touch preview.");
}
