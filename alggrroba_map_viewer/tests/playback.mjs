import assert from "node:assert/strict";

const colors = {
  base: [232, 232, 232], red: [240, 12, 16], green: [12, 240, 16], purple: [155, 16, 230], muted: [164, 161, 152],
};
const png = {
  base: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGN88eIFAymAiSTVDKMaiANMRKqDg1ENxACSQwkAgpgC2B/LBl0AAAAASUVORK5CYII=",
  red: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGP8wCPAQApgIkk1w6gG4gATkergYFQDMYDkUAIAZ8UBLKCzQfwAAAAASUVORK5CYII=",
  green: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGPk+SDAQApgIkk1w6gG4gATkergYFQDMYDkUAIAZuEBLA2NiCgAAAAASUVORK5CYII=",
  purple: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGOcLfCMgRTARJJqhlENxAEmItXBwagGYgDJoQQA/O8BsUWDspcAAAAASUVORK5CYII=",
  muted: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGNcsnAGAymAiSTVDKMaiANMRKqDg1ENxACSQwkA5X0B/cwe/acAAAAASUVORK5CYII=",
};

function frame(asset, captured) {
  return { asset, captured, minZoom: 7, maxZoom: 14, coverage: 100 };
}

export async function verifyBufferedPlayback(browser, origin) {
  const page = await browser.newPage({ viewport: { width: 940, height: 660 } });
  page.setDefaultTimeout(20_000);
  const base = { id: "topography", title: "Topographic map", group: "Reference maps", kind: "static", legend: [],
    frames: [frame("base", "")] };
  const detailed = { ...base, id: "mtn25", title: "Detailed topography", frames: [frame("detail", "")] };
  const ndvi = { id: "ndvi", title: "Greenness · NDVI", group: "Vegetation and ecosystem condition", kind: "satellite", legend: [],
    gapFill: { freshDays: 45, staleColor: "#a4a198" },
    frames: [frame("purple", "2017-01-02"), frame("red", "2017-01-05"), frame("green", "2017-01-09")].map((entry) => ({
      ...entry, gapQuality: { observed: 20, carried: 0, seeded: 0, stale: 80, missing: 0, areaPixels: 100 },
    })) };
  const manifest = { title: "Playback fixture", revision: "qa", base: base.id, defaultLayer: ndvi.id, layers: [base, detailed, ndvi],
    start: "2017-01-01", end: "2017-01-09", coverage: [], bounds: [-2.8, 36.9, -2.5, 37.05],
    boundary: { type: "Polygon", coordinates: [[[-2.8, 36.9], [-2.5, 36.9], [-2.5, 37.05], [-2.8, 37.05], [-2.8, 36.9]]] } };

  let releaseRed;
  const redDelay = new Promise((resolve) => { releaseRed = resolve; });
  const requested = new Set();
  const cachedZooms = [];
  await page.route(/\/api\/archives(?:\/|$)/, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === "/api/archives") return route.fulfill({ json: { archives: [{ id: "playback", title: manifest.title }] } });
    if (path === "/api/archives/playback") return route.fulfill({ json: manifest });
    const asset = path.split("/").at(-4);
    if (route.request().resourceType() === "fetch") cachedZooms.push(Number(path.split("/").at(-3)));
    requested.add(asset);
    if (asset === "red") await redDelay;
    const color = asset === "base" ? "base" : asset === "detail" ? "red" : !url.searchParams.has("palette") ? "muted" : asset;
    return route.fulfill({ contentType: "image/png", body: Buffer.from(png[color], "base64") });
  });
  await page.addInitScript(() => {
    window.mapSamples = [];
    window.sampleMaps = true;
    const context = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(kind, options) {
      if (kind !== "webgl" && kind !== "webgl2") return context.call(this, kind, options);
      const gl = context.call(this, kind, { ...options, preserveDrawingBuffer: true });
      if (gl) {
        const pixel = new Uint8Array(4);
        const sample = () => {
          if (window.sampleMaps) {
            gl.readPixels(gl.drawingBufferWidth >> 1, gl.drawingBufferHeight >> 1, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
            window.mapSamples.push([...pixel]);
          }
          requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
      }
      return gl;
    };
  });
  const near = (pixel, color) => pixel && color.every((level, index) => Math.abs(level - pixel[index]) < 15);
  const colorVisible = (color) => page.waitForFunction((rgb) => {
    const pixel = window.mapSamples.at(-1);
    return pixel && rgb.every((level, index) => Math.abs(level - pixel[index]) < 15);
  }, color);

  try {
    await page.goto(origin + "/?area=playback");
    await colorVisible(colors.purple);
    assert.equal(await page.getByRole("slider", { name: "Timeline position" }).inputValue(), "0");
    assert.ok(requested.has("red") && requested.has("green"), "the next two maps start loading before playback");

    const playbackMap = page.getByRole("region", { name: "Playback map" });
    const datePanel = playbackMap.locator(".map-label");
    const grip = datePanel.getByRole("button", { name: "Move date panel" });
    const mapBounds = await playbackMap.boundingBox();
    const initial = await datePanel.boundingBox();
    assert.ok(initial.x - mapBounds.x < 24 && mapBounds.y + mapBounds.height - initial.y - initial.height < 45,
      "the date panel starts next to the playback controls");
    const handle = await grip.boundingBox();
    const x = handle.x + handle.width / 2;
    const y = handle.y + handle.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + 95, y - 70, { steps: 4 });
    await page.mouse.up();
    const moved = await datePanel.boundingBox();
    assert.ok(moved.x > initial.x + 80 && moved.y < initial.y - 60, "the date panel follows a pointer drag");
    await grip.press("ArrowRight");
    assert.ok((await datePanel.boundingBox()).x > moved.x, "the date panel can be moved by keyboard");
    const offset = await datePanel.evaluate((node) => [node.style.left, node.style.bottom]);
    const topo = page.getByRole("switch", { name: "Topographic map", exact: true });
    const detailSwitch = page.getByRole("switch", { name: "Detailed topography" });
    const topoOpacity = page.getByRole("slider", { name: "Topographic map opacity" });
    const detailedOpacity = page.getByRole("slider", { name: "Detailed topography opacity" });
    await topo.check();
    await topo.hover();
    await topoOpacity.waitFor();
    await page.getByRole("button", { name: "Pin Topographic map details" }).click();
    assert.ok(await topoOpacity.evaluate((input) => input === document.activeElement));
    await topoOpacity.press("End");
    await colorVisible(colors.base);
    await topoOpacity.press("Escape");
    await detailSwitch.check();
    await page.getByRole("button", { name: "Pin Detailed topography details" }).click();
    await detailedOpacity.press("End");
    await colorVisible(colors.red);
    await detailedOpacity.press("Home");
    await colorVisible(colors.base);
    await detailedOpacity.press("Escape");
    assert.ok(await topo.isChecked() && await detailSwitch.isChecked(), "both references are on independently");
    await topo.uncheck();
    await detailSwitch.uncheck();
    await colorVisible(colors.purple);
    const firstSample = await page.evaluate(() => window.mapSamples.length - 1);
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.getByText("Buffering the next map…", { exact: true }).waitFor();
    assert.ok(near(await page.evaluate(() => window.mapSamples.at(-1)), colors.purple));
    releaseRed();
    await colorVisible(colors.red);
    await colorVisible(colors.green);
    assert.deepEqual(await datePanel.evaluate((node) => [node.style.left, node.style.bottom]), offset,
      "changing dates preserves the panel position");
    await grip.press("Home");
    assert.equal(await datePanel.evaluate((node) => node.style.left), "", "Home returns to the default position");
    const samples = await page.evaluate((first) => window.mapSamples.slice(first), firstSample);
    assert.ok(samples.every((pixel) => [colors.purple, colors.red, colors.green].some((color) => near(pixel, color))),
      "no basemap flash or partly faded frame was drawn");

    await page.getByRole("button", { name: "Pause", exact: true }).click();
    await page.getByRole("slider", { name: "Playback speed" }).press("End");
    await page.getByText("25 fps", { exact: true }).waitFor();
    await page.evaluate(() => {
      window.sampleMaps = false;
      window.fastDates = [];
      const date = document.querySelector('[data-testid="display-date"]');
      new MutationObserver(() => window.fastDates.push({ at: performance.now(), text: date.textContent }))
        .observe(date, { childList: true, characterData: true, subtree: true });
    });
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.waitForFunction(() => window.fastDates.length >= 30);
    const fast = await page.evaluate(() => window.fastDates.slice(-25));
    const measured = 24 * 1000 / (fast.at(-1).at - fast[0].at);
    assert.ok(measured >= 20, `cached playback reached ${measured.toFixed(1)} fps at the 25 fps setting`);
    const order = ["2 Jan 2017", "5 Jan 2017", "9 Jan 2017"];
    assert.ok(fast.slice(1).every(({ text }, index) => text === order[(order.indexOf(fast[index].text) + 1) % 3]),
      "cached playback preserves every date in order");
    assert.ok(cachedZooms.length > 0, "the current view was cached before fast playback");
    const cachedBeforeReplay = cachedZooms.length;
    await page.getByRole("button", { name: "Pause", exact: true }).click();
    await page.evaluate(() => { window.fastDates.length = 0; });
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.waitForFunction(() => window.fastDates.length >= 6);
    assert.equal(cachedZooms.length, cachedBeforeReplay, "replaying the same view reads its prepared cache");

    const overviewZoom = Math.max(...cachedZooms);
    await page.getByRole("region", { name: "Playback map" }).getByRole("button", { name: "Zoom in" }).click();
    await page.getByRole("button", { name: "Play", exact: true }).waitFor();
    await page.waitForTimeout(500);
    const zoomedCache = page.waitForRequest((request) => {
      const path = new URL(request.url()).pathname.split("/");
      return request.resourceType() === "fetch" && path.includes("tiles") && Number(path.at(-3)) > overviewZoom;
    });
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await zoomedCache;
    await page.waitForFunction(() => !document.querySelector('[aria-label="Playback cache"]'));
    await page.getByRole("button", { name: "Pause", exact: true }).click();
    assert.ok(Math.max(...cachedZooms) > overviewZoom, "zooming in prepares higher resolution tiles");

    await page.evaluate(() => { window.sampleMaps = true; });
    const showAge = page.getByRole("checkbox", { name: "Show observation age" });
    await page.getByText("80.0% over 45 days old", { exact: true }).waitFor();
    await showAge.check();
    await colorVisible(colors.muted);
    await page.evaluate(() => { window.fastDates.length = 0; });
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.waitForFunction(() => window.fastDates.length >= 6);
    assert.ok(near(await page.evaluate(() => window.mapSamples.at(-1)), colors.muted), "cached playback uses the selected observation age colors");
    await showAge.uncheck();
    await page.getByRole("button", { name: "Play", exact: true }).waitFor();
    await page.evaluate(() => { window.fastDates.length = 0; });
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.waitForFunction(() => window.fastDates.length >= 6);
    const fastPixel = await page.evaluate(() => window.mapSamples.at(-1));
    assert.ok([colors.purple, colors.red, colors.green].some((color) => near(fastPixel, color)),
      "cached playback returns to normal NDVI colors");
    await topo.check();
    await colorVisible(colors.base);
    assert.equal(await page.getByRole("button", { name: "Pause", exact: true }).count(), 1);
    await topo.uncheck();
    console.log(`Verified ${measured.toFixed(1)} fps cached playback and a higher-resolution zoom cache.`);
  } finally {
    releaseRed();
    await page.close();
  }
}
