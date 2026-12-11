import assert from "node:assert/strict";

const colors = {
  base: [232, 232, 232], red: [240, 12, 16], green: [12, 240, 16], purple: [155, 16, 230],
};
const png = {
  base: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGN88eIFAymAiSTVDKMaiANMRKqDg1ENxACSQwkAgpgC2B/LBl0AAAAASUVORK5CYII=",
  red: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGP8wCPAQApgIkk1w6gG4gATkergYFQDMYDkUAIAZ8UBLKCzQfwAAAAASUVORK5CYII=",
  green: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGPk+SDAQApgIkk1w6gG4gATkergYFQDMYDkUAIAZuEBLA2NiCgAAAAASUVORK5CYII=",
  purple: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAI0lEQVR4nGOcLfCMgRTARJJqhlENxAEmItXBwagGYgDJoQQA/O8BsUWDspcAAAAASUVORK5CYII=",
};

function frame(asset, captured) {
  return { asset, captured, minZoom: 7, maxZoom: 7, coverage: 100 };
}

export async function verifyBufferedPlayback(browser, origin) {
  const page = await browser.newPage({ viewport: { width: 940, height: 660 } });
  const base = { id: "topography", title: "Topographic map", group: "Reference maps", kind: "static", legend: [],
    frames: [frame("base", "")] };
  const ndvi = { id: "ndvi", title: "Greenness · NDVI", group: "Vegetation and ecosystem condition", kind: "satellite", legend: [],
    frames: [frame("red", "2017-01-02"), frame("green", "2017-01-05"), frame("purple", "2017-01-09")] };
  const manifest = { title: "Playback fixture", revision: "qa", base: base.id, defaultLayer: ndvi.id, layers: [base, ndvi],
    start: "2017-01-01", end: "2017-01-09", coverage: [], bounds: [-2.8, 36.9, -2.5, 37.05],
    boundary: { type: "Polygon", coordinates: [[[-2.8, 36.9], [-2.5, 36.9], [-2.5, 37.05], [-2.8, 37.05], [-2.8, 36.9]]] } };

  let releaseRed;
  const redDelay = new Promise((resolve) => { releaseRed = resolve; });
  const requested = new Set();
  await page.route(/\/api\/archives(?:\/|$)/, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/archives") return route.fulfill({ json: { archives: [{ id: "playback", title: manifest.title }] } });
    if (path === "/api/archives/playback") return route.fulfill({ json: manifest });
    const asset = path.split("/").at(-4);
    requested.add(asset);
    if (asset === "red") await redDelay;
    return route.fulfill({ contentType: "image/png", body: Buffer.from(png[asset], "base64") });
  });
  await page.addInitScript(() => {
    window.mapSamples = [];
    const context = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(kind, options) {
      if (kind !== "webgl" && kind !== "webgl2") return context.call(this, kind, options);
      const gl = context.call(this, kind, { ...options, preserveDrawingBuffer: true });
      if (gl) {
        const pixel = new Uint8Array(4);
        const sample = () => {
          gl.readPixels(gl.drawingBufferWidth >> 1, gl.drawingBufferHeight >> 1, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
          window.mapSamples.push([...pixel]);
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
    assert.ok(requested.has("red") && requested.has("green"), "the next two maps start loading before playback");
    const firstSample = await page.evaluate(() => window.mapSamples.length - 1);
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.getByText("Buffering the next map…", { exact: true }).waitFor();
    assert.ok(near(await page.evaluate(() => window.mapSamples.at(-1)), colors.purple));
    releaseRed();
    await colorVisible(colors.red);
    await colorVisible(colors.green);
    const samples = await page.evaluate((first) => window.mapSamples.slice(first), firstSample);
    assert.ok(samples.every((pixel) => [colors.purple, colors.red, colors.green].some((color) => near(pixel, color))),
      "no basemap flash or partly faded frame was drawn");
  } finally {
    releaseRed();
    await page.close();
  }
}
