import assert from "node:assert/strict";

export async function verifyVillageCores(browser, origin) {
  const page = await browser.newPage({ viewport: { width: 1200, height: 840 } });
  page.setDefaultTimeout(15_000);
  try {
    // The center is in Terque. A sample just west of it is outside all settlement polygons.
    const [w, s, e, n] = [-2.605, 36.9784, -2.589, 36.9884];
    const day = "2024-06-03";
    const frame = { minZoom: 7, maxZoom: 15, coverage: 100 };
    const manifest = {
      title: "Terque", revision: "qa", base: "mtn25", defaultLayer: "ndvi", start: day, end: day, coverage: [],
      bounds: [w, s, e, n], boundary: { type: "Polygon", coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] },
      layers: [
        { id: "mtn25", title: "Detailed topography", group: "Reference maps", kind: "static", legend: [],
          frames: [{ ...frame, asset: "detail", captured: "" }] },
        { id: "ndvi", title: "Greenness", group: "Vegetation and ecosystem condition", kind: "satellite", legend: [],
          frames: [{ ...frame, asset: "green", captured: day }] },
      ],
    };
    const tiles = await page.evaluate(() => {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 256;
      const ctx = canvas.getContext("2d");
      return ["lime", "red"].map((color) => {
        ctx.fillStyle = color;
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        return canvas.toDataURL().split(",")[1];
      });
    });
    await page.route("**/*", (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (request.method() !== "GET" || url.origin !== origin) return route.abort();
      const path = url.pathname;
      if (path === "/api/archives") return route.fulfill({ json: { archives: [{ id: "cores", title: manifest.title }] } });
      if (path === "/api/archives/cores") return route.fulfill({ json: manifest });
      if (path === "/api/map-notes") return route.fulfill({ json: { notes: { features: [] } } });
      if (path.startsWith("/api/import/")) return route.fulfill({ json: { state: "idle" } });
      if (path.startsWith("/api/archives/cores/tiles/")) {
        const png = tiles[path.includes("/detail/") ? 1 : 0];
        return route.fulfill({ contentType: "image/png", body: Buffer.from(png, "base64") });
      }
      return path.startsWith("/api/") ? route.abort() : route.continue();
    });
    await page.addInitScript(() => {
      const context = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function(kind, options) {
        if (kind.startsWith("webgl")) options = { ...options, preserveDrawingBuffer: true };
        return context.call(this, kind, options);
      };
    });
    const checkPixels = (inside, outside) => page.waitForFunction(([center, west]) => {
      const canvas = document.querySelector("canvas.maplibregl-canvas");
      const gl = canvas?.getContext("webgl2");
      if (!gl) return false;
      function color(x) {
        const pixel = new Uint8Array(4);
        gl.readPixels(Math.floor(gl.drawingBufferWidth * x), gl.drawingBufferHeight >> 1, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
        if (pixel[0] > 250 && pixel[1] < 5) return "topography";
        if (pixel[0] < 10 && pixel[1] > 235) return "ndvi";
        return "other";
      }
      return color(0.5) === center && color(0.4) === west;
    }, [inside, outside]);

    await page.goto(origin + "/?area=cores");
    await checkPixels("ndvi", "ndvi");
    const toggle = page.getByRole("switch", { name: "Detailed topography" });
    assert.equal(await toggle.isChecked(), false);
    await page.getByRole("button", { name: "Pin Detailed topography details" }).click();
    const card = page.getByRole("dialog", { name: "Detailed topography" });
    const slider = card.getByRole("slider");
    const full = card.getByRole("button", { name: "Full map", exact: true });
    const cores = card.getByRole("button", { name: "Village cores only", exact: true });
    const original = await slider.inputValue();
    await cores.click();
    assert.equal(await cores.getAttribute("aria-pressed"), "true");
    assert.ok(await toggle.isChecked());
    assert.equal(await slider.inputValue(), "100");
    await checkPixels("topography", "ndvi");
    await full.click();
    assert.equal(await slider.inputValue(), original);
    await slider.press("End");
    await checkPixels("topography", "topography");
    await cores.click();
    await checkPixels("topography", "ndvi");
    await slider.press("Home");
    await checkPixels("ndvi", "ndvi");
    await full.click();
    assert.equal(await slider.inputValue(), "100");
    await checkPixels("topography", "topography");
  } finally {
    await page.close();
  }
}
