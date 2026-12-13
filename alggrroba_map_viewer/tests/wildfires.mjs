import assert from "node:assert/strict";
import { niceDate } from "../src/timeline.js";

export async function verifyWildfires(browser, origin, folder) {
  const endpoint = origin + "/api/archives/andarax";
  const archive = await fetch(endpoint);
  if (!archive.ok) return;
  const manifest = await archive.json();
  if (!manifest.wildfires?.available) return;
  const fires = await fetch(endpoint + "/wildfires").then((response) => response.json());
  const terque = fires.features.find((item) => item.id === "terque-2019-07-13");
  const alhama = fires.features.find((item) => item.id === "alhama-2014-03-25");
  assert.ok(terque && alhama, "both verified fire perimeters are in the local archive");

  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(20_000);
  const external = [];
  const failures = [];
  const geometry = alhama.geometry;
  const ring = geometry.type === "MultiPolygon" ? geometry.coordinates[0] : geometry.coordinates;
  await page.route("**/*", (route) => {
    const url = route.request().url();
    if (url === origin + "/api/map-notes") {
      return route.fulfill({ json: { notes: { type: "FeatureCollection", features: [{
        id: "qa-fire-roi", type: "Feature", properties: { name: "QA study polygon" },
        geometry: { type: "Polygon", coordinates: ring },
      }] } } });
    }
    if (url.startsWith(origin + "/") || url.startsWith("blob:") || url.startsWith("data:")) return route.continue();
    external.push(url);
    return route.abort();
  });
  page.on("pageerror", (error) => failures.push(error.message));
  page.on("response", (response) => {
    if (response.status() >= 400) failures.push(String(response.status()) + " " + response.url());
  });

  try {
    await page.goto(origin + "/?area=andarax");
    const layer = manifest.layers.find((item) => item.id === "ndvi-3day-saved");
    assert.ok(layer);
    const layerButton = page.getByRole("button", { name: layer.title, exact: true });
    if ((await layerButton.getAttribute("aria-pressed")) !== "true") await layerButton.click();
    const scrubber = page.getByRole("slider", { name: "Timeline position" });
    const text = page.getByTestId("capture-note");
    await text.filter({ hasText: niceDate(layer.frames.at(-1).periodEnd) }).waitFor();
    if (layer.mixedCadence) {
      const months = layer.frames.filter((item) => item.interval === "month");
      assert.equal(months.length, 108);
      assert.equal(months[0].periodStart, "2008-01-01");
      assert.equal(months.at(-1).periodEnd, "2016-12-31");
      await scrubber.press("Home");
      await text.filter({ hasText: "USGS Landsat" }).waitFor();
      const values = await page.getByRole("link", { name: "Download analysis data" }).getAttribute("href");
      assert.equal((await fetch(origin + values, { method: "HEAD" })).status, 200);
    }

    await page.getByRole("checkbox", { name: "Wildfires", exact: true }).check();
    await page.locator("input[aria-label='Start date']").fill("2019-06-25");
    await page.locator("input[aria-label='End date']").fill("2019-07-26");
    await page.getByTestId("display-date").filter({ hasText: /Jul 2019/ }).waitFor();
    await scrubber.press("Home");
    await page.getByTestId("display-date").filter({ hasText: /Jun 2019/ }).waitFor();
    assert.equal(await page.getByRole("status", { name: "Wildfires starting in playback" }).count(), 0);
    await page.getByRole("checkbox", { name: "Loop" }).uncheck();
    await page.getByRole("button", { name: "Play", exact: true }).click();
    const notices = page.getByRole("status", { name: "Wildfires starting in playback" });
    await notices.getByRole("button", { name: /Terque/ }).waitFor();
    await page.getByRole("button", { name: "Open wildfire Terque · Sierra de Gádor" }).waitFor();
    await page.getByRole("button", { name: "Pause", exact: true }).waitFor();
    await notices.getByRole("button", { name: /Terque/ }).waitFor({ state: "hidden", timeout: 12_000 });

    await page.getByRole("checkbox", { name: "Loop" }).check();
    await page.getByRole("slider", { name: "Playback speed" }).press("End");
    await page.evaluate(() => {
      window.wildfirePlaybackTimes = [];
      const date = document.querySelector('[data-testid="display-date"]');
      new MutationObserver(() => window.wildfirePlaybackTimes.push(performance.now()))
        .observe(date, { childList: true, characterData: true, subtree: true });
    });
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.waitForFunction(() => window.wildfirePlaybackTimes.length >= 30);
    const times = await page.evaluate(() => window.wildfirePlaybackTimes.slice(-25));
    const measured = 24 * 1000 / (times.at(-1) - times[0]);
    assert.ok(measured >= 20, "cached wildfire playback reached " + measured.toFixed(1) + " fps");
    await page.getByRole("button", { name: "Pause", exact: true }).click();

    await page.getByRole("button", { name: "Browse fires" }).click();
    const details = page.getByRole("complementary", { name: "Wildfire details" });
    await details.getByRole("combobox", { name: "Wildfire event" }).selectOption(alhama.id);
    await details.getByText("Official perimeter", { exact: true }).waitFor();
    await page.getByRole("switch", { name: "Topographic map", exact: true }).check();
    await details.getByRole("button", { name: "Zoom to perimeter" }).click();
    await details.getByRole("combobox", { name: "Saved region of interest" }).selectOption("qa-fire-roi");
    await details.getByText(/ha overlap/).waitFor();
    const observed = fires.comparisons[alhama.id]?.options[0];
    assert.ok(observed && observed.pairedPercent > 0);
    await details.getByRole("button", { name: "Before / after", exact: true }).click();
    const reference = page.getByRole("region", { name: "Reference date map" });
    await reference.getByText(niceDate(observed.frames.before.captured), { exact: true }).waitFor();
    await page.getByRole("region", { name: "Playback map" })
      .getByText(niceDate(observed.frames.after.captured), { exact: true }).waitFor();
    await details.getByRole("button", { name: "NDVI change", exact: true }).click();
    await page.getByText("Observed greenness change", { exact: true }).waitFor();
    assert.equal(await reference.count(), 0);
    const difference = await details.getByRole("link", { name: "Change GeoTIFF" }).getAttribute("href");
    assert.equal((await fetch(origin + difference, { method: "HEAD" })).status, 200);
    await page.screenshot({ path: folder + "/wildfire-change.png" });
    await details.getByRole("button", { name: "Close wildfire details" }).click();
    await scrubber.waitFor();
    assert.deepEqual(external, []);
    assert.deepEqual(failures, []);
    console.log("Verified wildfire notices, ROI overlap, offline comparisons and " + measured.toFixed(1) + " fps cached playback with the wildfire overlay.");
  } finally {
    await page.close();
  }
}
