import assert from "node:assert/strict";
import { niceDate } from "../src/timeline.js";

export async function verifyWildfires(browser, origin, folder) {
  const endpoint = origin + "/api/archives/andarax";
  const archive = await fetch(endpoint);
  if (!archive.ok) return;
  const manifest = await archive.json();
  if (!manifest.wildfires?.available) return;
  const noticeSeconds = 2.5;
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
    if (url === endpoint) {
      return route.fulfill({ json: { ...manifest, wildfires: { ...manifest.wildfires, noticeSeconds } } });
    }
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
    await text.filter({ hasText: niceDate(layer.frames[0].periodStart) }).waitFor();
    assert.equal(await scrubber.inputValue(), "0");
    await page.getByRole("button", { name: "Exact dates", exact: true }).click();
    await text.filter({ hasText: niceDate(layer.frames[0].periodStart) }).waitFor();
    if (layer.mixedCadence) {
      const months = layer.frames.filter((item) => item.interval === "month");
      assert.equal(months.length, 108);
      assert.equal(months[0].periodStart, "2008-01-01");
      assert.equal(months.at(-1).periodEnd, "2016-12-31");
      await text.filter({ hasText: "USGS Landsat" }).waitFor();
      const values = await page.getByRole("link", { name: "Download analysis data" }).getAttribute("href");
      assert.equal((await fetch(origin + values, { method: "HEAD" })).status, 200);

      const dateLabel = page.getByTestId("display-date");
      const skipSparse = page.getByRole("checkbox", { name: "Skip Landsat months below 70% coverage" });
      assert.ok(await skipSparse.isChecked());
      await page.getByLabel("Start date").fill("2011-06-01");
      await page.getByLabel("End date").fill("2011-09-30");
      await dateLabel.filter({ hasText: /^June 2011$/ }).waitFor();
      await scrubber.press("End");
      await dateLabel.filter({ hasText: /^September 2011$/ }).waitFor();
      await scrubber.press("ArrowLeft");
      await text.filter({ hasText: "Landsat 7 scan-line gaps" }).waitFor();
      assert.equal(await dateLabel.textContent(), "August 2011");
      const partialValues = await page.getByRole("link", { name: "Download analysis data" }).getAttribute("href");
      assert.equal((await fetch(origin + partialValues, { method: "HEAD" })).status, 200);

      await page.getByRole("checkbox", { name: "Loop" }).uncheck();
      await scrubber.press("Home");
      await dateLabel.filter({ hasText: /^June 2011$/ }).waitFor();
      await dateLabel.evaluate((node) => {
        window.landsatPlaybackDates = [];
        new MutationObserver(() => window.landsatPlaybackDates.push(node.textContent))
          .observe(node, { childList: true, characterData: true, subtree: true });
      });
      const play = page.getByRole("button", { name: "Play", exact: true });
      await play.click();
      await dateLabel.filter({ hasText: /^September 2011$/ }).waitFor();
      await play.waitFor();
      assert.deepEqual(await page.evaluate(() => window.landsatPlaybackDates), ["September 2011"]);

      await skipSparse.uncheck();
      await scrubber.press("Home");
      await dateLabel.filter({ hasText: /^June 2011$/ }).waitFor();
      await page.evaluate(() => { window.landsatPlaybackDates.length = 0; });
      await play.click();
      await dateLabel.filter({ hasText: /^September 2011$/ }).waitFor();
      await play.waitFor();
      assert.deepEqual(await page.evaluate(() => window.landsatPlaybackDates), ["July 2011", "August 2011", "September 2011"]);
      await skipSparse.check();
    }

    assert.ok(await page.getByRole("checkbox", { name: "Wildfires", exact: true }).isChecked(),
      "the wildfire overlay is enabled by default when available");
    const symbols = page.locator(".map-symbols");
    const symbolToggle = symbols.getByText("Map symbols", { exact: true });
    const dashedOutline = symbols.getByText("Dashed red outline from a satellite record", { exact: true });
    assert.ok(!await dashedOutline.isVisible(), "the map symbols legend starts collapsed");
    await symbolToggle.press("Enter");
    await dashedOutline.waitFor();
    await symbols.getByText("Region of interest", { exact: true }).waitFor();
    await symbolToggle.click();
    await dashedOutline.waitFor({ state: "hidden" });
    await page.locator("input[aria-label='Start date']").fill("2019-06-25");
    await page.locator("input[aria-label='End date']").fill("2019-07-26");
    await page.getByTestId("display-date").filter({ hasText: /Jun 2019/ }).waitFor();
    assert.equal(await scrubber.inputValue(), "0");
    const playback = page.getByRole("region", { name: "Playback map" });
    const notices = playback.locator(".wildfire-notice");
    const popupName = "Open wildfire " + terque.properties.name;
    const notice = notices.filter({ has: page.getByRole("button", { name: popupName, exact: true }) });
    assert.equal(await notices.count(), 0, "scrubbing does not announce a fire");
    await page.getByRole("checkbox", { name: "Loop" }).uncheck();
    await playback.evaluate((map, name) => {
      let appeared;
      const observer = new MutationObserver(() => {
        const visible = [...map.querySelectorAll(".wildfire-notice button")].some((button) => button.ariaLabel === name);
        if (visible) appeared ??= performance.now();
        else if (appeared != null) {
          window.fireNoticeDuration = performance.now() - appeared;
          observer.disconnect();
        }
      });
      observer.observe(map, { childList: true, subtree: true });
    }, popupName);
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await notice.getByText(niceDate(terque.properties.start), { exact: false }).waitFor();
    await page.getByRole("button", { name: "Pause", exact: true }).waitFor();
    const initial = await playback.locator(".wildfire-leader").evaluate(line => line.getPointAtLength(0).x);
    const canvas = await playback.locator(".maplibregl-canvas").boundingBox();
    const x = canvas.x + canvas.width / 2;
    const y = canvas.y + canvas.height / 5;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x - 60, y, { steps: 4 });
    await page.mouse.up();
    await page.waitForFunction(left => document.querySelector(".wildfire-leader")?.getPointAtLength(0).x < left - 30, initial);
    await notice.waitFor({ state: "detached", timeout: 6000 });
    const duration = await page.evaluate(() => window.fireNoticeDuration);
    assert.ok(Math.abs(duration - noticeSeconds * 1000) < 800, "the notice expires on the configured timer");

    await page.getByRole("checkbox", { name: "Loop" }).check();
    await page.getByRole("slider", { name: "Playback speed" }).press("End");
    await page.evaluate(() => {
      window.wildfirePlaybackTimes = [];
      window.juneMarkerCounts = [];
      const date = document.querySelector('[data-testid="display-date"]');
      new MutationObserver(() => {
        window.wildfirePlaybackTimes.push(performance.now());
        if (date.textContent.includes("Jun 2019")) {
          window.juneMarkerCounts.push(document.querySelectorAll(".wildfire-notice").length);
        }
      }).observe(date, { childList: true, characterData: true, subtree: true });
    });
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.waitForFunction(() => window.wildfirePlaybackTimes.length >= 30);
    const counts = await page.evaluate(() => window.juneMarkerCounts);
    assert.ok(counts.length >= 2 && counts.every(n => n === 0), "the July alert never carries into June when looping");
    const times = await page.evaluate(() => window.wildfirePlaybackTimes.slice(-25));
    const measured = 24 * 1000 / (times.at(-1) - times[0]);
    assert.ok(measured >= 20, "cached wildfire playback reached " + measured.toFixed(1) + " fps");
    await page.getByRole("button", { name: "Pause", exact: true }).click();
    await scrubber.press("End");
    await notice.waitFor({ state: "detached" });

    await page.getByRole("button", { name: "Browse fires" }).click();
    const details = page.getByRole("complementary", { name: "Wildfire details" });
    const eventList = details.getByRole("combobox", { name: "Wildfire event" });
    await eventList.selectOption(terque.id);
    await notice.waitFor();
    await scrubber.press("Home");
    await page.getByTestId("display-date").filter({ hasText: /Jun 2019/ }).waitFor();
    await notice.waitFor({ state: "detached" });
    assert.equal(await eventList.inputValue(), terque.id, "rewinding hides the marker without losing the open details");
    await eventList.selectOption(alhama.id);
    await details.getByText("Official perimeter", { exact: true }).waitFor();
    const selectedMarker = playback.getByRole("button", { name: "Open wildfire " + alhama.properties.name, exact: true });
    await selectedMarker.waitFor();
    const overlay = page.getByRole("checkbox", { name: "Wildfires", exact: true });
    await overlay.uncheck();
    await selectedMarker.waitFor({ state: "detached" });
    await overlay.check();
    await selectedMarker.waitFor();
    await page.getByRole("switch", { name: "Topographic map", exact: true }).check();
    await details.getByRole("button", { name: "Zoom to perimeter" }).click();
    await details.getByRole("combobox", { name: "Saved region of interest" }).selectOption("qa-fire-roi");
    await details.getByText(/ha overlap/).waitFor();
    const observed = fires.comparisons[alhama.id]?.options[0];
    assert.ok(observed && observed.pairedPercent > 0);
    await details.getByRole("link", { name: "ΔNDVI", exact: true }).hover();
    await page.getByRole("tooltip").filter({ hasText: "Change in Normalized Difference Vegetation Index" }).waitFor();
    await details.getByRole("button", { name: "Before / after", exact: true }).click();
    const reference = page.getByRole("region", { name: "Reference date map" });
    await reference.getByText(niceDate(observed.frames.before.captured), { exact: true }).waitFor();
    await page.getByRole("region", { name: "Playback map" })
      .getByText(niceDate(observed.frames.after.captured), { exact: true }).waitFor();
    await selectedMarker.click();
    assert.equal(await reference.count(), 1, "clicking the selected marker keeps the comparison open");
    await details.getByRole("button", { name: "NDVI change", exact: true }).click();
    await page.getByText("Observed greenness change", { exact: true }).waitFor();
    assert.equal(await reference.count(), 0);
    const difference = await details.getByRole("link", { name: "Change GeoTIFF" }).getAttribute("href");
    assert.equal((await fetch(origin + difference, { method: "HEAD" })).status, 200);
    await page.screenshot({ path: folder + "/wildfire-change.png" });
    await details.getByRole("button", { name: "Close wildfire details" }).click();
    await selectedMarker.waitFor({ state: "detached" });
    await scrubber.waitFor();

    // The November 2023 fires include two nearby sites in Dalías. Their alerts
    // should remain distinct and clickable through the end of fast playback.
    const monthly = manifest.layers.find(item => item.id === "ndvi-monthly-fused");
    const cluster = fires.features.filter(f => f.properties.start?.startsWith("2023-11"));
    if (monthly && cluster.length >= 2 && monthly.frames.some(f => f.periodStart === "2023-12-01")) {
      await page.getByRole("button", { name: monthly.title, exact: true }).click();
      await page.getByRole("button", { name: "Fit area", exact: true }).click();
      await page.getByRole("group", { name: "Timeline interval" }).getByRole("button", { name: "2023" }).click();
      await page.getByTestId("display-date").filter({ hasText: "January 2023" }).waitFor();
      await page.getByRole("checkbox", { name: "Loop" }).uncheck();
      await page.getByRole("button", { name: "Play", exact: true }).click();
      await page.getByTestId("display-date").filter({ hasText: "December 2023" }).waitFor();
      await notices.nth(cluster.length - 1).waitFor();
      const bounds = await playback.boundingBox();
      const boxes = [await playback.locator(".map-label").boundingBox()];
      for (const card of await notices.all()) {
        const box = await card.boundingBox();
        assert.ok(box && box.x >= bounds.x && box.x + box.width <= bounds.x + bounds.width &&
          box.y >= bounds.y && box.y + box.height <= bounds.y + bounds.height);
        assert.ok(boxes.every(b => b.x >= box.x + box.width || box.x >= b.x + b.width ||
          b.y >= box.y + box.height || box.y >= b.y + b.height), "fire cards avoid each other and the date panel");
        boxes.push(box);
      }
      assert.equal(await playback.locator(".wildfire-leader[d]").count(), boxes.length - 1);
    }
    assert.deepEqual(external, []);
    assert.deepEqual(failures, []);
    console.log("Verified wildfire notices, ROI overlap, offline comparisons and " + measured.toFixed(1) + " fps cached playback with the wildfire overlay.");
  } finally {
    await page.close();
  }
}
