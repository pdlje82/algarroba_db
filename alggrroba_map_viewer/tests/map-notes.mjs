import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm, rmdir } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";

export async function verifyMapNotes(browser, archiveOrigin, python, folder) {
  const directory = await mkdtemp(join(tmpdir(), "map-notes-browser-"));
  let server;
  let page;
  let origin;

  async function openViewer() {
    server = spawn(python, ["server.py", "--data-dir", directory, "--port", "0"],
      { stdio: ["ignore", "pipe", "inherit"], windowsHide: true });
    const output = createInterface({ input: server.stdout });
    const [ready] = await once(output, "line", { signal: AbortSignal.timeout(10_000) });
    output.close();
    origin = new URL(ready.split(" ").at(-1)).origin;
    page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(20_000);
    // Read the installed imagery, with all note writes going exclusively to the temporary directory.
    await page.route(/\/api\/archives(?:\/|$)/, async (route) => {
      const { pathname, search } = new URL(route.request().url());
      const response = await page.request.get(archiveOrigin + pathname + search);
      await route.fulfill({ response });
    });
    await page.goto(origin + "/?area=alhama");
    await page.getByTestId("capture-note").filter({ hasText: /Captured/ }).waitFor();
  }

  async function closeViewer() {
    await page?.close();
    if (server && server.exitCode === null && server.signalCode === null) {
      const exited = once(server, "exit");
      server.kill();
      await exited;
    }
  }

  function button(name) {
    return page.getByRole("button", { name, exact: true });
  }

  function playback() {
    return page.getByRole("region", { name: "Playback map" });
  }

  async function mapPoint(x, y) {
    const canvas = playback().locator("canvas.maplibregl-canvas");
    const box = await canvas.boundingBox();
    await canvas.click({ position: { x: box.width * x, y: box.height * y } });
  }

  async function notes() {
    const response = await fetch(origin + "/api/map-notes");
    assert.ok(response.ok);
    return (await response.json()).notes;
  }

  async function view() {
    return playback().getByRole("img", { name: "Saved point of interest" }).evaluate(async (pin) => {
      let transform = pin.style.transform;
      let lastMove = performance.now();
      while (performance.now() - lastMove < 160) {
        await new Promise(requestAnimationFrame);
        if (pin.style.transform !== transform) {
          transform = pin.style.transform;
          lastMove = performance.now();
        }
      }
      const map = pin.closest(".map-pane");
      const viewport = map.getBoundingClientRect();
      const marker = pin.getBoundingClientRect();
      return {
        x: marker.left + marker.width / 2 - (viewport.left + viewport.width / 2),
        y: marker.bottom - (viewport.top + viewport.height / 2),
        scale: map.querySelector(".maplibregl-ctrl-scale").textContent,
      };
    });
  }

  try {
    await openViewer();
    await button("Map notes").click();
    await button("Add marker").click();
    await mapPoint(0.55, 0.47);
    await button("Save marker").click();
    await playback().getByRole("img", { name: "Saved point of interest" }).waitFor();
    await button("Draw ROI").click();
    for (const point of [[0.38, 0.35], [0.66, 0.35], [0.66, 0.63], [0.38, 0.63]]) await mapPoint(...point);
    await button("Undo corner").click();
    await mapPoint(0.38, 0.64);
    await button("Save ROI").click();
    await button("Redraw ROI").waitFor();
    const saved = await notes();
    assert.equal(saved.features.length, 2);
    const ring = saved.features.find((item) => item.id === "roi").geometry.coordinates[0];
    assert.equal(ring.length, 5);
    assert.deepEqual(ring[0], ring.at(-1), "the saved GeoJSON closes the polygon");
    assert.deepEqual(saved, JSON.parse(await readFile(join(directory, "map-notes.geojson"), "utf8")));

    await button("Redraw ROI").click();
    for (const point of [[0.38, 0.35], [0.66, 0.64], [0.66, 0.35], [0.38, 0.64]]) await mapPoint(...point);
    await button("Save ROI").click();
    await page.getByRole("alert").filter({ hasText: "The region edges must not cross." }).waitFor();
    await page.keyboard.press("Escape");
    assert.deepEqual(await notes(), saved, "canceling an invalid redraw preserves both saved features");

    await button("Map notes").click();
    await playback().getByRole("button", { name: "Zoom in" }).click();
    const zoomed = await view();
    const canvas = await playback().locator("canvas.maplibregl-canvas").boundingBox();
    const start = { x: canvas.x + canvas.width / 2, y: canvas.y + canvas.height / 2 };
    await page.mouse.move(start.x, start.y);
    await page.mouse.down();
    await page.mouse.move(start.x - 55, start.y + 20, { steps: 8 });
    await page.mouse.up();
    const before = await view();
    assert.ok(Math.abs(before.x - zoomed.x) > 10, "the camera was panned before testing layer changes");
    await button("Elevation").click();
    await page.getByTestId("capture-note").filter({ hasText: /IGN/ }).waitFor();
    const after = await view();
    assert.equal(after.scale, before.scale, "switching to a static map preserves zoom");
    assert.ok(Math.abs(after.x - before.x) <= 2 && Math.abs(after.y - before.y) <= 2, "switching layers preserves the geographic center");
    await button("Greenness · NDVI").click();
    await button("Compare dates").click();
    await page.getByRole("region", { name: "Reference date map" }).getByRole("img", { name: "Saved point of interest" }).waitFor();
    await button("Compare dates").click();
    await page.screenshot({ path: join(folder, "saved-map-notes.png") });

    await closeViewer();
    await openViewer();
    assert.deepEqual(await notes(), saved, "both features survive a full server and browser restart");
    await playback().getByRole("img", { name: "Saved point of interest" }).waitFor();
    await button("Map notes").click();
    await page.getByText("4 corners", { exact: true }).waitFor();
    await button("Remove marker").click();
    await button("Add marker").waitFor();
    assert.deepEqual((await notes()).features.map((item) => item.id), ["roi"]);
    console.log("Verified saved markers and polygons across a restart, and a stable view across layer changes.");
  } finally {
    await closeViewer();
    for (const name of ["map-notes.geojson", "map-notes.lock", "map-notes.tmp"]) {
      await rm(join(directory, name), { force: true });
    }
    await rmdir(directory);
  }
}
