import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm, rmdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";

export async function verifyMapNotes(browser, archiveOrigin, python, folder) {
  const directory = await mkdtemp(join(tmpdir(), "map-notes-browser-"));
  const file = join(directory, "map-notes.geojson");
  const legacy = { type: "FeatureCollection", features: [
    { type: "Feature", id: "marker", properties: { name: "Point of interest" },
      geometry: { type: "Point", coordinates: [-2.572, 36.955] } },
    { type: "Feature", id: "roi", properties: { name: "Region of interest" },
      geometry: { type: "Polygon", coordinates: [[[-2.58, 36.949], [-2.57, 36.95], [-2.572, 36.956], [-2.58, 36.949]]] } },
  ] };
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
    if (page && !page.isClosed()) {
      await page.unrouteAll({ behavior: "ignoreErrors" });
      await page.close();
    }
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

  async function dragFirstCorner(dx, dy) {
    const handle = button("Move corner 1");
    await handle.hover();
    const box = await handle.boundingBox();
    await page.mouse.down();
    await page.mouse.move(box.x + box.width/2 + dx, box.y + box.height/2 + dy, {steps:6});
    await page.getByText("Corner 1", {exact:true}).waitFor();
  }

  async function notes() {
    const response = await fetch(origin + "/api/map-notes");
    assert.ok(response.ok);
    return (await response.json()).notes;
  }

  function pin(name) {
    return playback().locator(".map-note-marker").filter({has:page.getByRole("img", { name, exact: true })});
  }

  function option(label) {
    return page.getByRole("checkbox", { name: "Show " + label + " for Water tank", exact: true });
  }

  async function toggle(label, enabled) {
    const saved = page.waitForResponse(response => response.url().endsWith("/api/map-notes")
      && response.request().method() === "POST");
    await option(label).setChecked(enabled);
    assert.ok((await saved).ok());
  }

  async function view() {
    return pin("Carob terrace").evaluate(async (pin) => {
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
    const original = JSON.stringify(legacy, null, 2);
    await writeFile(file, original);
    await openViewer();
    await pin("Point of interest").waitFor();
    assert.equal(await readFile(file, "utf8"), original, "opening old notes needs no rewrite");

    await button("Probes & Regions").click();
    assert.ok(await page.getByRole("checkbox", {name: "Show measurement for Point of interest"}).isChecked());
    await button("Add probe").click();
    await page.getByRole("textbox", { name: "Probe name" }).fill("Olive terrace");
    const measure = page.getByRole("group", { name: "Region size" });
    assert.equal(await measure.count(), 0);
    await mapPoint(0.55, 0.47);
    await button("Save probe").click();
    await pin("Olive terrace").waitFor();
    await button("Add probe").click();
    await page.getByRole("textbox", { name: "Probe name" }).fill("Water tank");
    await mapPoint(0.66, 0.49);
    await button("Save probe").click();
    await pin("Water tank").waitFor();
    assert.ok(await option("symbol").isChecked());
    assert.ok(await option("measurement").isChecked());
    await toggle("measurement", false);
    assert.ok(await option("symbol").isChecked());
    await toggle("symbol", false);
    await pin("Water tank").waitFor({state:"hidden"});
    await button("Draw ROI").click();
    await page.getByRole("textbox", { name: "ROI name" }).fill("Upper plot");
    await measure.waitFor();
    await mapPoint(0.38, 0.35);
    await mapPoint(0.66, 0.35);
    const drawing = playback().locator("canvas.maplibregl-canvas");
    const bounds = await drawing.boundingBox();
    const third = {x:Math.floor(bounds.width*0.66),y:Math.floor(bounds.height*0.63)};
    await drawing.hover({position:third});
    await measure.getByText("Next corner").waitFor();
    assert.ok(await button("Save ROI").isDisabled(), "the cursor is not a placed vertex");
    const preview = await measure.innerText();
    assert.match(preview,/m²|ha/);
    await drawing.click({position:third});
    await measure.getByText("Placed").waitFor();
    const triangle = await measure.innerText();
    assert.equal(triangle,preview.replace("Next corner","Placed"));
    await mapPoint(0.38, 0.63);
    await button("Undo corner").click();
    assert.equal(await measure.innerText(),triangle);
    await mapPoint(0.38, 0.64);
    await button("Save ROI").click();
    await button("Edit Upper plot").waitFor();
    assert.equal(await measure.count(),0);
    await button("Draw ROI").click();
    await page.getByRole("textbox", { name: "ROI name" }).fill("Southern slope");
    for (const point of [[0.46, 0.66], [0.62, 0.66], [0.63, 0.76]]) await mapPoint(...point);
    await button("Save ROI").click();
    await button("Edit Southern slope").waitFor();
    const beforeRename = await notes();
    assert.equal(beforeRename.features.length, 6);
    assert.equal(new Set(beforeRename.features.map((note) => note.id)).size, 6);
    assert.deepEqual(beforeRename.features.slice(0, 2), legacy.features, "new notes preserve the legacy pair");
    const ring = beforeRename.features.find((item) => item.properties.name === "Upper plot").geometry.coordinates[0];
    assert.equal(ring.length, 5);
    assert.deepEqual(ring[0], ring.at(-1), "the saved GeoJSON closes the polygon");

    await button("Edit Olive terrace").click();
    await page.getByRole("textbox", { name: "Probe name" }).fill("Carob terrace");
    await button("Save probe").click();
    await pin("Carob terrace").waitFor();
    await pin("Olive terrace").waitFor({ state: "hidden" });
    const saved = await notes();
    const expected = structuredClone(beforeRename);
    expected.features.find((note) => note.properties.name === "Olive terrace").properties.name = "Carob terrace";
    assert.deepEqual(saved, expected, "renaming a probe preserves its location, ID, and other notes");
    assert.deepEqual(saved, JSON.parse(await readFile(file, "utf8")));

    await button("Edit Upper plot").click();
    await measure.getByText("Region", {exact:true}).waitFor();
    assert.equal(await playback().locator(".region-handle").count(),4);
    const initialSize = await measure.innerText();
    const grid = measure.locator(".region-limit").first();
    const initialGrid = await grid.innerText();
    assert.ok(await button("Save ROI").isDisabled());
    await dragFirstCorner(-32, 12);
    const movedSize = await measure.innerText();
    assert.notEqual(await grid.innerText(), initialGrid, "grid limits update before the drop");
    assert.deepEqual(await notes(), saved, "live preview only edits a draft");
    await page.mouse.up();
    await measure.getByText("Region", {exact:true}).waitFor();
    assert.equal(await measure.innerText(), movedSize.replace("Corner 1","Region"));
    await button("Move corner 2").press("Shift+ArrowLeft");
    await button("Undo move").click();
    assert.equal(await measure.innerText(), movedSize.replace("Corner 1","Region"));
    await button("Undo move").click();
    assert.equal(await measure.innerText(), initialSize, "undo restores the complete drag in one step");
    assert.ok(await button("Save ROI").isDisabled());
    await dragFirstCorner(bounds.width * .32, bounds.height * .11);
    await page.mouse.up();
    await measure.getByText("Edges cross").waitFor();
    assert.ok(await button("Save ROI").isDisabled(), "a crossed outline cannot be saved");
    await button("Cancel").click();
    assert.equal(await playback().locator(".region-handle").count(),0);
    assert.deepEqual(await notes(), saved, "canceling corner edits preserves the saved polygon");

    await button("Edit Upper plot").click();
    await button("Redraw ROI").click();
    await measure.waitFor();
    for (const point of [[0.38, 0.35], [0.66, 0.64], [0.66, 0.35], [0.38, 0.64]]) await mapPoint(...point);
    await button("Save ROI").click();
    await page.getByRole("alert").filter({ hasText: "The region edges must not cross." }).waitFor();
    await page.keyboard.press("Escape");
    assert.equal(await measure.count(),0);
    assert.deepEqual(await notes(), saved, "canceling an invalid redraw preserves all saved notes");

    await button("Probes & Regions").click();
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
    await page.getByRole("region", { name: "Reference date map" }).getByRole("img", { name: "Carob terrace" }).waitFor();
    await button("Compare dates").click();
    await page.screenshot({ path: join(folder, "saved-map-notes.png") });

    await closeViewer();
    await openViewer();
    assert.deepEqual(await notes(), saved, "all features survive a full server and browser restart");
    await pin("Carob terrace").waitFor();
    await pin("Water tank").waitFor({state:"hidden"});
    await button("Probes & Regions").click();
    assert.ok(!await option("symbol").isChecked());
    assert.ok(!await option("measurement").isChecked());
    await toggle("symbol", true);
    await pin("Water tank").waitFor();
    assert.ok(!await option("measurement").isChecked());
    await button("Edit Southern slope").waitFor();
    await page.getByText("4 corners", { exact: true }).waitFor();
    await button("Remove Water tank").click();
    await pin("Water tank").waitFor({ state: "hidden" });
    assert.deepEqual((await notes()).features, saved.features.filter((item) => item.properties.name !== "Water tank"));
    await button("Edit Upper plot").click();
    await dragFirstCorner(-32, 12);
    await page.mouse.up();
    await button("Save ROI").click();
    await button("Edit Upper plot").waitFor();
    const moved = (await notes()).features.find(item => item.properties.name === "Upper plot");
    const newRing = moved.geometry.coordinates[0];
    assert.equal(moved.id, saved.features.find(item => item.properties.name === "Upper plot").id);
    assert.notDeepEqual(newRing[0],ring[0]);
    assert.deepEqual(newRing.at(-1),newRing[0], "the closing point follows the first corner");
    assert.deepEqual(newRing.slice(1,-1),ring.slice(1,-1), "only the dragged corner changed");
    assert.deepEqual(JSON.parse(await readFile(file, "utf8")).features.find(item => item.id === moved.id),moved);
    console.log("Verified probes, visibility, live polygon edits, undo, cancel, saving, legacy notes and stable views across a restart.");
  } finally {
    await closeViewer();
    for (const name of ["map-notes.geojson", "map-notes.lock", "map-notes.tmp"]) {
      await rm(join(directory, name), { force: true });
    }
    await rmdir(directory);
  }
}
