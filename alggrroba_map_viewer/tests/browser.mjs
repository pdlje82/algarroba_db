import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { hasSatelliteGaps, niceDate } from "../src/timeline.js";
import { verifyMapNotes } from "./map-notes.mjs";
import { verifyBufferedPlayback } from "./playback.mjs";
import { verifyWildfires } from "./wildfires.mjs";
import { verifyGlossary } from "./glossary.mjs";

const port = 18772;
const origin = "http://127.0.0.1:" + port;
const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const server = spawn(python, ["server.py", "--port", String(port)], { stdio: "inherit", windowsHide: true });
const folder = "test-results";
await mkdir(folder, { recursive: true });

let browser;
try {
  let reachable = false;
  for (let i = 0; i < 40 && !reachable; i += 1) {
    reachable = await fetch(origin + "/api/archives").then((result) => result.ok, () => false);
    if (!reachable) await sleep(250);
  }
  assert.ok(reachable, "isolated viewer server is running");
  const index = await fetch(origin + "/api/archives/alhama").then((result) => result.json());
  assert.equal(index.layers.find((layer) => layer.id === "ndvi").frames.length, 42);
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(20_000);
  const external = [];
  const failures = [];
  let tiles = 0;
  await page.route("**/*", (route) => {
    const url = route.request().url();
    if (url.startsWith(origin + "/") || url.startsWith("blob:") || url.startsWith("data:")) return route.continue();
    external.push(url);
    return route.abort();
  });
  page.on("pageerror", (error) => failures.push(error.message));
  page.on("response", (response) => {
    if (response.status() === 200 && response.url().includes("/tiles/")) tiles += 1;
    if (response.status() >= 400) failures.push(String(response.status()) + " " + response.url());
  });
  await page.goto(origin + "/");
  const importToggle = page.getByRole("button", { name: "Map import", exact: true });
  await importToggle.click();
  const importPanel = page.getByRole("region", { name: "Map import" });
  const byLayer = importPanel.getByRole("button", { name: "By layer", exact: true });
  const batch = importPanel.getByRole("button", { name: "Batch import", exact: true });
  const cardFor = (job) => importPanel.locator(`.import-card[data-import-job="${job}"]`);
  await cardFor("ndvi").waitFor();
  await batch.click();
  await importPanel.getByRole("progressbar", { name: "Twice-weekly import progress" }).waitFor();
  await importPanel.getByText(/windows checked/).waitFor();
  await importPanel.getByText("Recent import log", { exact: true }).click();
  await importPanel.getByRole("list", { name: "Import log entries" })
    .or(importPanel.getByText("No import messages yet.", { exact: true })).waitFor();
  await importToggle.press("Escape");
  await importPanel.waitFor({ state: "hidden" });
  await page.getByRole("combobox", { name: "Map area" }).selectOption("alhama");
  const note = page.getByTestId("capture-note");
  const date = page.getByTestId("display-date");
  // Alhama has empty calendar slots before the first capture.
  await note.filter({ hasText: "Captured 28 Feb 2017" }).waitFor();
  await importToggle.click();
  await cardFor("ndvi").waitFor();
  assert.equal(await importPanel.getByRole("button", { name: /^View (NDVI source|extra dates)$/ }).count(), 0);
  await importToggle.press("Escape");
  assert.ok(tiles > 0, "observed map tiles loaded");
  const greennessHelp = page.getByRole("button", { name: "Greenness · NDVI", exact: true });
  const guide = page.locator(".layer-status-card");
  await greennessHelp.hover();
  await guide.locator(".layer-status-sources").getByText("Source data", { exact: true }).waitFor();
  await guide.getByText("On this PC", { exact: true }).waitFor();
  await guide.getByText("In viewer", { exact: true }).waitFor();
  assert.match(await guide.textContent(), /Sentinel-2/);
  await guide.getByText("Processing and validation", { exact: true }).waitFor();
  assert.equal(await guide.evaluate((card) => card.contains(document.activeElement)), false, "hover leaves keyboard focus alone");
  const heading = guide.locator(".layer-card-heading");
  await heading.hover();
  await page.mouse.move(1380, 360);
  await sleep(250);
  assert.ok(await guide.isVisible(), "a short pointer slip does not close the menu");
  await heading.hover();
  await sleep(350);
  assert.ok(await guide.isVisible(), "returning to the menu cancels closing");
  await page.mouse.move(1380, 360);
  await guide.waitFor({ state: "hidden", timeout: 1500 });
  const pin = page.getByRole("button", { name: "Pin Greenness · NDVI details", exact: true });
  await pin.click();
  assert.equal(await pin.getAttribute("aria-pressed"), "true");
  await page.mouse.move(1380, 360);
  await sleep(600);
  const layerDetails = page.getByRole("dialog", { name: "Greenness · NDVI", exact: true });
  await layerDetails.getByText("Processing and validation", { exact: true }).click();
  await layerDetails.getByText("Pre-processing", { exact: true }).waitFor();
  await layerDetails.getByText("Viewer processing", { exact: true }).waitFor();
  await layerDetails.getByText("Compare with", { exact: true }).waitFor();
  await page.keyboard.press("Escape");
  await layerDetails.waitFor({ state: "hidden" });
  assert.equal(await pin.getAttribute("aria-pressed"), "false");
  assert.ok(await pin.evaluate((button) => button === document.activeElement));
  await page.getByRole("button", { name: "Elevation", exact: true }).focus();
  await guide.getByText("Elevation", { exact: true }).waitFor();
  await page.keyboard.press("Escape");
  await guide.waitFor({ state: "hidden" });
  await page.screenshot({ path: folder + "/alhama.png" });

  const interval = page.getByRole("group", { name: "Timeline interval" });
  const button = (name) => interval.getByRole("button", { name, exact: true });
  const scrubber = page.getByRole("slider", { name: "Timeline position" });
  const cadence = page.getByRole("combobox", { name: "Timeline cadence" });
  const captures = index.layers.find((layer) => layer.id === "ndvi").frames;
  const checkYears = async (...years) => {
    const dates = captures.map((frame) => frame.captured).filter((day) => years.includes(day.slice(0, 4))).sort();
    assert.equal(await scrubber.getAttribute("max"), String(dates.length - 1));
    await date.filter({ hasText: niceDate(dates[0]) }).waitFor();
    assert.equal(await scrubber.inputValue(), "0");
    assert.deepEqual(await interval.locator('.interval-years [aria-pressed="true"]').allTextContents(), years);
  };
  assert.equal(await button("All years").getAttribute("aria-pressed"), "true");
  assert.equal(await page.getByLabel("Start date", { exact: true }).count(), 0);
  const multiple = interval.getByRole("checkbox", { name: "Select multiple" });
  assert.equal(await multiple.isChecked(), false);
  await cadence.selectOption("captures");
  await button("2024").click();
  await checkYears("2024");
  await button("2017").click();
  await checkYears("2017");
  await button("2017").press("Space");
  await checkYears("2017");
  await button("2024").click({ modifiers: ["Shift"] });
  await checkYears("2024");
  await multiple.check();
  await checkYears("2024");
  await button("2017").press("Space");
  await checkYears("2017", "2024");
  await page.getByLabel("Season or month").selectOption("6");
  const june = captures.filter(({ captured }) => /^(2017|2024)-06-/.test(captured));
  assert.equal(await scrubber.getAttribute("max"), String(june.length - 1));
  await page.getByLabel("Season or month").selectOption("all");
  await checkYears("2017", "2024");
  await scrubber.press("End");
  await date.filter({ hasText: /2024/ }).waitFor();
  await button("2017").click();
  await checkYears("2024");
  await button("2024").click();
  assert.equal(await button("All years").getAttribute("aria-pressed"), "true");
  await button("2022").click();
  await button("2020").click({ modifiers: ["Shift"] });
  await checkYears("2020", "2021", "2022");
  await button("Exact dates").click();
  assert.equal(await multiple.count(), 0);
  await page.getByLabel("Start date", { exact: true }).fill("2017-02-28");
  await page.getByLabel("End date", { exact: true }).fill("2017-02-28");
  await date.filter({ hasText: "28 Feb 2017" }).waitFor();
  assert.equal(await scrubber.isDisabled(), true);
  await button("Choose years").click();
  await checkYears("2020", "2021", "2022");
  assert.equal(await multiple.isChecked(), true);
  await multiple.uncheck();
  await checkYears("2020", "2021", "2022");
  await button("2021").click();
  await checkYears("2021");
  await button("All years").click();
  assert.equal(await scrubber.getAttribute("max"), String(captures.length - 1));
  await cadence.selectOption("slots");

  await page.getByRole("combobox", { name: "Season or month" }).selectOption("summer");
  await note.filter({ hasText: "Captured 30 Jul 2017" }).waitFor();
  await page.getByRole("button", { name: "Compare dates" }).click();
  await page.getByText("Showing 2017-02-28").waitFor();
  await page.getByRole("combobox", { name: "Reference date" }).selectOption("ndvi-2024-06-03");
  await page.getByText("Showing 2024-06-03").waitFor();
  assert.equal(await page.locator("canvas.maplibregl-canvas").count(), 2);
  await page.getByRole("region", { name: "Playback map" }).getByRole("button", { name: "Zoom in" }).click();
  await page.waitForFunction(() => {
    const scales = [...document.querySelectorAll(".maplibregl-ctrl-scale")].map((element) => element.textContent);
    return scales.length === 2 && scales[0] === scales[1];
  });
  await page.screenshot({ path: folder + "/compare-dates.png" });

  await page.getByRole("button", { name: "Compare dates" }).click();
  await page.getByRole("combobox", { name: "Season or month" }).selectOption("all");
  await button("Exact dates").click();
  await page.locator("input[aria-label='Start date']").fill("2017-03-02");
  await page.locator("input[aria-label='End date']").fill("2017-03-09");
  await date.filter({ hasText: "2 Mar 2017" }).waitFor();
  await scrubber.press("End");
  await note.filter({ hasText: "Reused from 28 Feb 2017" }).waitFor();
  assert.match(await date.textContent(), /Mar 2017/);
  const file = await page.getByRole("link", { name: "Download analysis data" }).getAttribute("href");
  const value = await fetch(origin + file);
  assert.equal(value.status, 200);
  assert.match(value.headers.get("content-disposition"), /ndvi-2017-02-28.*\.tif/);
  await value.body.cancel();

  await page.getByRole("button", { name: "Rágol weather station", exact: true }).click();
  await page.getByText("Station observations", { exact: true }).waitFor();
  await page.getByRole("button", { name: "Find station on map" }).click();

  await page.getByRole("button", { name: "Aerial photographs", exact: true }).click();
  await date.filter({ hasText: "1956–57" }).waitFor();
  assert.equal(await scrubber.inputValue(), "0");
  assert.equal(await button("All years").getAttribute("aria-pressed"), "true");
  assert.deepEqual(await interval.locator(".interval-years button").allTextContents(), ["1956", "2022"]);
  await page.getByRole("button", { name: "Next frame" }).click();
  await date.filter({ hasText: "July 2022" }).waitFor();
  const regional = await fetch(origin + "/api/archives/al20");
  if (regional.ok) {
    const loadingRegion = page.waitForResponse(origin + "/api/archives/al20");
    await page.getByRole("combobox", { name: "Map area" }).selectOption("al20");
    await page.getByText(/AL20 · 32 municipalities/).waitFor();
    const region = await (await loadingRegion).json();
    assert.equal(region.boundaryValues.crs, "4326");
    const greenness = region.layers.find((item) => item.id === "ndvi");
    if (greenness) {
      await note.filter({ hasText: niceDate(greenness.frames[0].captured) }).waitFor();
      assert.match(await note.textContent(), /valid/);
      if (hasSatelliteGaps(greenness, region) && greenness.frames.length > 1) {
        assert.equal(await page.getByRole("combobox", { name: "Timeline cadence" }).inputValue(), "captures");
        await page.getByText(/Captures in \d+ of \d+ years/).waitFor();
        const latest = greenness.frames.at(-1);
        await scrubber.press("End");
        await note.filter({ hasText: niceDate(latest.captured) }).waitFor();
        await page.getByRole("button", { name: "Previous frame" }).click();
        await note.filter({ hasText: "Captured " + niceDate(greenness.frames.at(-2).captured) }).waitFor();
        await page.getByRole("checkbox", { name: "Loop" }).uncheck();
        await page.getByRole("button", { name: "Play", exact: true }).click();
        await note.filter({ hasText: "Captured " + niceDate(latest.captured) }).waitFor();
        await page.getByRole("button", { name: "Play", exact: true }).waitFor();
        await page.getByRole("checkbox", { name: "Loop" }).check();
      }
    }
    for (const [id, resolution] of [["rgb", "10 m"], ["ndmi", "20 m"]]) {
      const satellite = region.layers.find((item) => item.id === id);
      if (!satellite) continue;
      assert.equal(satellite.resolution, resolution);
      await page.getByRole("button", { name: satellite.title, exact: true }).click();
      const valueLink = page.locator(`a[download][href*="/${id}-"]`);
      await valueLink.waitFor();
      const headers = await fetch(origin + await valueLink.getAttribute("href"), { method: "HEAD" });
      assert.equal(headers.status, 200);
      assert.match(headers.headers.get("content-disposition"), /\.tif/);
    }
    const rain = region.layers.find((item) => item.id === "pti-rain");
    if (rain) {
      await page.getByRole("button", { name: "Rainfall · PTI-grid", exact: true }).click();
      await note.filter({ hasText: /[234] days/ }).waitFor();
      const weatherFile = await page.getByRole("link", { name: "Download analysis data" }).getAttribute("href");
      const headers = await fetch(origin + weatherFile, { method: "HEAD" });
      assert.equal(headers.status, 200);
      assert.match(headers.headers.get("content-disposition"), /weather-pti.*csv/);
      await page.getByRole("combobox", { name: "Timeline cadence" }).selectOption("daily");
      await note.filter({ hasText: /^\d{4}-\d{2}-\d{2}$/ }).waitFor();
      const observed = new Set();
      const duplicate = rain.frames.find((item) => item.interval === "daily" &&
        (observed.has(item.asset) ? true : (observed.add(item.asset), false)));
      assert.ok(duplicate, "identical weather frames share a tile asset");
      await page.getByRole("button", { name: "Compare dates" }).click();
      await page.getByRole("combobox", { name: "Reference date" }).selectOption(duplicate.captured + "-daily");
      await page.getByText("Showing " + duplicate.captured, { exact: true }).waitFor();
      await page.getByRole("button", { name: "Compare dates" }).click();
    }
    const landCover = region.layers.find((item) => item.id === "land-cover");
    if (landCover) {
      assert.deepEqual(landCover.frames.map((item) => item.captured.slice(0, 4)),
        ["1956", "1977", "1984", "1999", "2003", "2007"]);
      assert.deepEqual(landCover.frames.map((item) => item.values.column),
        ["DES_UC56", "DES_UC77", "DES_UC84", "DES_UC99", "DES_UC03", "DES_UC07"]);
      await page.getByRole("button", { name: "Land-cover surveys", exact: true }).click();
      await date.filter({ hasText: /^1956$/ }).waitFor();
      await page.getByRole("button", { name: "Next frame" }).click();
      await date.filter({ hasText: /^1977$/ }).waitFor();
      const landCoverFile = await page.getByRole("link", { name: "Download analysis data" }).getAttribute("href");
      const headers = await fetch(origin + landCoverFile, { method: "HEAD" });
      assert.equal(headers.status, 200);
      assert.match(headers.headers.get("content-disposition"), /al20-land-cover.*\.gpkg/);
    }
    await page.getByRole("switch", { name: "Topographic map", exact: true }).check();
    if (region.layers.some((item) => item.id === "elevation")) {
      await page.getByRole("button", { name: "Elevation", exact: true }).click();
      await page.getByRole("link", { name: "Download analysis data" }).waitFor();
    }
    await page.screenshot({ path: folder + "/al20.png" });
  }
  assert.deepEqual(failures, []);
  assert.deepEqual(external, []);
  const approved = await fetch(origin + "/api/archives/andarax");
  if (approved.ok) {
    const manifest = await approved.json();
    await page.getByRole("combobox", { name: "Map area" }).selectOption("andarax");
    await page.getByRole("button", { name: "All layers", exact: true }).click();
    const catalog = page.locator(".sidebar.field-library");
    const search = catalog.getByRole("searchbox", { name: "Search layers" });
    const details = page.locator(".field-inspector");
    const findLayer = async id => {
      await search.fill(id);
      const row = catalog.locator('.field-row[data-layer-id="' + id + '"]');
      await row.waitFor();
      return row;
    };
    const inspect = async layer => {
      const row = await findLayer(layer.id);
      const pin = row.getByRole("button", { name: "Inspect " + layer.title, exact: true });
      await pin.click();
      assert.equal(await pin.getAttribute("aria-pressed"), "true");
      await details.locator(".field-intro h2").filter({ hasText: layer.title }).waitFor();
    };
    const detailed = manifest.layers.find((layer) => layer.id === "mtn25");
    if (detailed) {
      const row = await findLayer(detailed.id);
      const reference = row.getByRole("switch", { name: detailed.title, exact: true });
      const tile = page.waitForResponse((response) =>
        response.url().includes("/andarax-mtn25-") && response.ok());
      await reference.click();
      await tile;
      const ndvi = await findLayer("ndvi");
      await ndvi.getByRole("button", { name: "Greenness · NDVI", exact: true }).click();
      assert.equal(await catalog.getByRole("button", { name: "All layers", exact: true }).getAttribute("aria-pressed"), "true");
      await findLayer(detailed.id);
      assert.equal(await reference.getAttribute("aria-checked"), "true", "reference overlays stay enabled while changing the data layer");
      await catalog.getByText("Legend, sources & downloads", { exact: true }).click();
      await page.getByRole("region", { name: "Legend and source" }).getByRole("link", { name: /MTN25/ }).waitFor();
    }
    const unready = manifest.layerCatalog.filter((item) => !manifest.layers.some((ready) => ready.id === item.id));
    const mapTitle = await catalog.locator(".legend h3").textContent();
    for (const layer of unready) {
      // Unprepared layers can be inspected, but cannot replace the map.
      const row = await findLayer(layer.id);
      await row.locator(".layer-button").click();
      await details.locator(".field-intro h2").filter({ hasText: layer.title }).waitFor();
      assert.equal(await row.locator(".layer-button").getAttribute("aria-pressed"), "false");
      assert.equal(await details.getByRole("button", { name: "Show on map" }).count(), 0);
      assert.equal(await catalog.locator(".legend h3").textContent(), mapTitle);
      await details.locator(".layer-processing summary").click();
      await details.locator(".layer-processing dt").filter({ hasText: "Source data" }).waitFor();
    }
    const highlighted = importPanel.locator('.import-card[aria-current="true"]');
    const statusLayer = manifest.layerCatalog.find((item) => item.id === "ndvi-monthly-fused");
    if (statusLayer) {
      await inspect(statusLayer);
      await details.getByText("Source data and status", { exact: true }).click();
      await details.locator(".layer-checkpoints dt").filter({ hasText: "On this PC" }).first().waitFor();
      // The pinned inspector stays on the chosen layer while moving to its actions.
      const openStatus = details.getByRole("button", { name: "Open import status" });
      await openStatus.scrollIntoViewIfNeeded();
      const bounds = await openStatus.boundingBox();
      const card = await details.boundingBox();
      assert.ok(bounds.y >= card.y && bounds.y + bounds.height <= card.y + card.height, "the inspector can scroll to the import action");
      await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2, { steps: 24 });
      assert.ok(await openStatus.evaluate((button) => button.matches(":hover")), "the intended inspector stays open");
      await openStatus.click();
      const monthlyImport = importPanel.getByRole("region", { name: "Monthly NDVI since 2008", exact: true });
      await monthlyImport.waitFor();
      assert.equal(await monthlyImport.evaluate((element) => document.activeElement === element), true);
      await page.keyboard.press("Tab");
      assert.equal(await monthlyImport.getAttribute("aria-current"), "true", "highlight survives moving focus");
      assert.equal(await highlighted.count(), 1);
      // The first tab stop in the heading now previews the NDVI definition.
      await page.getByRole("tooltip").filter({ hasText: "Normalized Difference Vegetation Index" }).waitFor();
      await page.keyboard.press("Escape");
      assert.ok(await importPanel.isVisible());
      await page.keyboard.press("Escape");
      await importPanel.waitFor({ state: "hidden" });

      const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, serviceWorkers: "block" });
      await mobile.route("**/*", (route) => route.request().url().startsWith(origin + "/") &&
        route.request().method() === "GET" ? route.continue() : route.abort());
      await mobile.goto(origin + "/?area=andarax");
      await mobile.getByRole("searchbox", { name: "Search layers" }).fill(statusLayer.id);
      const touchPin = mobile.getByRole("button", { name: "Inspect " + statusLayer.title, exact: true });
      await touchPin.tap();
      assert.equal(await touchPin.getAttribute("aria-pressed"), "true", "one tap pins the inspector");
      const menu = mobile.locator(".field-inspector");
      await menu.locator(".field-intro h2").filter({ hasText: statusLayer.title }).waitFor();
      await menu.getByRole("button", { name: "Collapse details", exact: true }).tap();
      await menu.locator(".field-intro").waitFor({ state: "hidden" });
      await mobile.close();
    }
    const status = await fetch(origin + "/api/import/andarax").then((response) => response.json());
    const products = status.productGroups.flatMap((group) => group.items);
    const layers = [...manifest.layers, ...manifest.layerCatalog];
    for (const id of ["ndvi", "era5-land-rain"]) {
      const layer = layers.find((item) => item.id === id);
      const product = products.find((item) => item.layers.includes(id));
      if (id !== "ndvi" && (!layer || !product)) continue;
      await inspect(layer);
      await details.getByRole("button", { name: "Open import status" }).click();
      assert.equal(await highlighted.getAttribute("data-import-job"), product.id);
      await importToggle.click();
    }
    await search.fill("");
    await importToggle.click();
    await cardFor("ndvi").waitFor();
    assert.equal(await highlighted.count(), 0, "opening Map import directly clears the previous destination");
    const jobs = await importPanel.locator(".import-card[data-import-job]:visible").evaluateAll(
      (cards) => cards.map((card) => card.dataset.importJob));
    const order = ["wildfires", "ndvi", "extraNdvi", "hls", "monthly"].filter((job) => jobs.includes(job));
    assert.deepEqual(jobs.slice(0, order.length), order, "import cards group satellite sources and their derived timelines");
    assert.deepEqual(jobs.slice(order.length).sort(), products.map(({ id }) => id).filter((id) => id !== "ndvi").sort());
    assert.equal(await importPanel.getByText("Builds from saved maps", { exact: true }).count(), 0);
    assert.ok(!jobs.includes("gapFill") && !jobs.includes("saved"));
    assert.ok(!layers.some(({ id }) => ["ndvi-filled", "ndvi-3day-saved"].includes(id)));
    if (status.wildfires?.months > 0) {
      const report = cardFor("wildfires").getByRole("link", { name: "Download Landsat overlap check" });
      assert.equal(await report.getAttribute("href"), "/api/archives/andarax/validation/ndvi-history");
    }
    if (jobs.includes("monthly")) {
      await cardFor("monthly").getByRole("button", { name: "View NDVI source", exact: true }).click();
      assert.equal(await highlighted.getAttribute("data-import-job"), "ndvi");
      assert.equal(await highlighted.evaluate((card) => document.activeElement === card), true);
    }
    if (jobs.includes("extraNdvi")) {
      await cardFor("ndvi").getByRole("button", { name: "View extra dates", exact: true }).click();
      assert.equal(await highlighted.getAttribute("data-import-job"), "extraNdvi");
    }
    await batch.click();
    const selected = cardFor("selected");
    await selected.waitFor();
    for (const product of products) {
      assert.equal(await selected.getByRole("checkbox", { name: product.label, exact: true }).isChecked(),
        status.preferredProducts.includes(product.id));
    }
    await byLayer.click();
    const additional = manifest.layers.find((layer) => layer.id === "ndvi")?.frames.find((frame) => frame.supplemental);
    if (additional && status.extraNdvi?.imported > 0) {
      const endpoint = origin + "/api/archives/andarax";
      await page.route(endpoint, (route) => route.fulfill({ json: manifest }));
      const loaded = page.waitForResponse(endpoint);
      await cardFor("extraNdvi").getByRole("button", { name: "Load NDVI captures" }).click();
      await loaded;
      await catalog.getByRole("button", { name: "Greenness · NDVI", exact: true, pressed: true }).waitFor();
      assert.equal(await page.getByRole("combobox", { name: "Timeline cadence" }).inputValue(), "captures");
      await importToggle.press("Escape");
      await button("Exact dates").click();
      await page.locator("input[aria-label='Start date']").fill(additional.captured);
      await page.locator("input[aria-label='End date']").fill(additional.captured);
      await note.filter({ hasText: /Additional capture.+new pixels/ }).waitFor();
      await page.unroute(endpoint);
    }
  }
  await page.close();
  // Keep the map, playback and notes checks in short-lived Edge profiles.
  // Long-running profiles can leave locked files behind on Windows.
  await browser.close();
  browser = await chromium.launch({ channel: "msedge", headless: true });
  await verifyGlossary(browser, origin, folder);
  await verifyBufferedPlayback(browser, origin);
  await browser.close();
  browser = await chromium.launch({ channel: "msedge", headless: true });
  await verifyMapNotes(browser, origin, python, folder);
  await verifyWildfires(browser, origin, folder);
  console.log("Verified offline reference maps, hover and keyboard layer guides, and buffered playback.");
} finally {
  server.kill();
  await browser?.close();
}
