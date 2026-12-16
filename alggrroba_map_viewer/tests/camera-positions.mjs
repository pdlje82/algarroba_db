import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { labelEndpoint, verifyWildfireLabels } from "./wildfire-labels.mjs";

// Only the read-only server supplies imagery. All camera operations go to a
// separate viewer with a temporary directory, including after a server restart.
export async function verifyCameraPositions(browser, archiveOrigin, python) {
  const directory = await mkdtemp(join(tmpdir(), "camera-positions-"));
  const endpoint = "/api/terrain/andarax/cameras";
  const osmEndpoint = "/api/terrain/andarax/osm-settings";
  const hasOverlay = (await fetch(archiveOrigin + "/api/terrain/andarax").then(r => r.json())).osm?.studyOverlay;
  const overlay = () => page.getByRole("switch", { name: "OpenStreetMap", exact: true });
  const detail = name => page.locator(".field-inspector").getByRole("checkbox", { name, exact: true });
  const opacity = () => page.getByRole("slider", { name: "OpenStreetMap opacity" });
  const errors = [];
  let server, page, origin;
  const button = name => page.getByRole("button", { name, exact: true });
  const combo = () => page.getByRole("combobox", { name: "Camera position", exact: true });
  const tilt = () => page.getByLabel("Map tilt", { exact: true });
  const lens = () => page.getByLabel("Focal length", { exact: true });
  const nav = () => page.getByRole("group", { name: "3D navigation" });

  async function start() {
    server = spawn(python, ["-B", "server.py", "--data-dir", directory, "--port", "0"],
      { stdio: ["ignore", "pipe", "inherit"], windowsHide: true });
    const output = createInterface({ input: server.stdout });
    const [ready] = await once(output, "line", { signal: AbortSignal.timeout(10000) });
    output.close();
    origin = new URL(ready.split(" ").at(-1)).origin;
    page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(7500);
    page.on("pageerror", e => errors.push(e.message));
    await page.route(/\/api\/(archives|terrain)(\/|$)/, async route => {
      const { pathname, search } = new URL(route.request().url());
      if ([endpoint, osmEndpoint, labelEndpoint].includes(pathname)) return route.continue();
      assert.equal(route.request().method(), "GET");
      const response = await page.request.get(archiveOrigin + pathname + search);
      await route.fulfill({ response });
    });
    await page.goto(origin + "/?area=andarax");
    // The full regional archive can take several seconds to reopen on a busy drive.
    await button("3D").waitFor({ timeout: 30000 });
    const references = button("Reference maps");
    if (await references.getAttribute("aria-expanded") !== "true") await references.click();
    assert.equal(await combo().count(), 0);
    await button("3D").click();
    await page.waitForSelector(".camera-combo input:enabled");
    await tilt().waitFor();
  }
  async function stop() {
    if (page) {
      await page.unrouteAll({ behavior: "ignoreErrors" });
      await page.close();
      page = null;
    }
    if (server && server.exitCode === null && server.signalCode === null) {
      const exited = once(server, "exit");
      server.kill();
      await exited;
    }
  }
  async function select(name) {
    await button("Show camera positions").click();
    await page.getByRole("option", { name, exact: true }).click();
  }
  async function change(action) {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url() === origin + endpoint && r.request().method() === "POST"),
      button(action).click(),
    ]);
    const result = await response.json();
    assert.ok(response.ok(), result.error);
    await page.locator(".camera-combo input:enabled").waitFor();
    return result.positions;
  }
  try {
    await start();
    assert.equal(await combo().inputValue(), "");
    assert.ok(await button("Delete").isDisabled());
    await combo().dblclick();
    await combo().fill("  Sierra view  ");
    await tilt().fill("56");
    await lens().fill("18");
    await nav().getByRole("button", { name: "Reset north" }).press("ArrowRight");
    await nav().getByRole("button", { name: "Zoom in" }).click();
    await page.waitForTimeout(350);
    await nav().getByRole("button", { name: "Pan right" }).click();
    await page.waitForTimeout(350);
    const [first] = await change("Save");
    assert.equal(first.name, "Sierra view");
    assert.equal(Math.round(first.pitch), 56);
    assert.equal(first.focalLength, 18);
    await page.getByText("Position saved · 18 mm", { exact: true }).waitFor();
    assert.equal(Math.round(first.bearing), 5);
    await select("New item");
    await combo().dblclick();
    await combo().fill("Terque");
    await tilt().press("Home");
    await lens().fill("120");
    await nav().getByRole("button", { name: "Reset north" }).click();
    await button("Fit area").click();
    await page.waitForTimeout(400);
    const saved = await change("Save");
    assert.deepEqual(saved.map(item => item.name), ["Sierra view", "Terque"]);
    assert.notEqual(saved[1].zoom, first.zoom);
    assert.equal(saved[1].pitch, 0);
    assert.equal(saved[1].focalLength, 120);
    if (hasOverlay) {
      await overlay().check();
      await button("Inspect OpenStreetMap").click();
      await detail("Village names").uncheck();
      await detail("Settlement outlines").check();
      await detail("Paths and tracks").check();
      const written = page.waitForResponse(r => r.url() === origin + osmEndpoint &&
        r.request().method() === "POST" && r.request().postDataJSON().opacity === 63);
      await opacity().fill("37");
      await opacity().fill("63");
      assert.deepEqual((await (await written).json()).settings, {
        enabled: true, places: false, water: true, settlements: true,
        roads: false, streets: false, paths: true, opacity: 63,
      });
    }
    await stop();

    await start();
    assert.equal(await combo().inputValue(), first.name);
    if (hasOverlay) {
      await page.getByRole("switch", { name: "OpenStreetMap", checked: true }).waitFor();
      await button("Inspect OpenStreetMap").click();
      assert.equal(await detail("Village names").isChecked(), false);
      assert.equal(await detail("Settlement outlines").isChecked(), true);
      assert.equal(await detail("Watercourses").isChecked(), true);
      assert.equal(await detail("Roads").isChecked(), false);
      assert.equal(await detail("Local streets").isChecked(), false);
      assert.equal(await detail("Paths and tracks").isChecked(), true);
      assert.equal(await opacity().inputValue(), "63");
      await button("Close layer details").click();
      console.log("Verified OpenStreetMap detail choices, visibility and opacity across a server and browser restart.");
    }
    await button("Show camera positions").click();
    assert.equal(await page.locator(".camera-list li small").allTextContents().then(values => values.join()), "18 mm,120 mm");
    await combo().press("Escape");
    await button("Compare dates").click();
    await select(first.name);
    await page.waitForFunction(() => document.querySelector('[aria-label="Map tilt"]').value === "56");
    await page.waitForTimeout(500);
    assert.equal(await lens().inputValue(), "18");
    const restored = await change("Save");
    assert.equal(restored.length, 2);
    for (const key of ["zoom", "pitch", "bearing", "center", "focalLength"]) {
      const values = [first[key]].flat();
      assert.ok([restored[0][key]].flat().every((n, i) => Math.abs(n - values[i]) < 1e-5), key);
    }
    await combo().press("ArrowDown");
    await combo().press("ArrowDown");
    await combo().press("Enter");
    await page.waitForFunction(() => document.querySelector('[aria-label="Map tilt"]').value === "0");
    assert.equal(await combo().inputValue(), "Terque");
    assert.equal(await lens().inputValue(), "120");
    await tilt().fill("36");
    await lens().fill("52");
    const updated = await change("Save");
    assert.equal(updated.length, 2);
    assert.equal(Math.round(updated[1].pitch), 36);
    assert.equal(updated[1].focalLength, 52);
    assert.deepEqual(await change("Delete"), [restored[0]]);
    assert.equal(await combo().inputValue(), first.name);
    assert.deepEqual(await change("Delete"), []);
    assert.equal(await combo().inputValue(), "");
    await select("New item");
    assert.ok(await combo().isEditable());
    assert.ok(await button("Delete").isDisabled());

    // A view from a previous version has no lens. Selecting it must restore
    // the old projection, even when the last used lens is different.
    const { token } = await (await page.request.get(origin + endpoint)).json();
    const legacy = { ...first };
    delete legacy.focalLength;
    const created = await page.request.post(origin + endpoint, {
      headers: { "X-Map-Import-Token": token, Origin: origin },
      data: { action: "save", previous: null, position: legacy },
    });
    assert.ok(created.ok());
    await button("2D").click();
    await button("3D").click();
    await page.locator(".camera-combo input:enabled").waitFor();
    assert.equal(await lens().inputValue(), "52");
    await combo().press("Enter");
    assert.equal(await lens().inputValue(), "36");
    await lens().fill("47");
    const [upgraded] = await change("Save");
    assert.equal(upgraded.focalLength, 47);
    if (hasOverlay) {
      assert.ok(await overlay().isChecked(), "camera changes preserve the overlay");
      const hidden = page.waitForResponse(r => r.url() === origin + osmEndpoint && r.request().method() === "POST");
      await overlay().uncheck();
      assert.equal((await (await hidden).json()).settings.enabled, false);
      await stop();
      await start();
      assert.equal(await overlay().isChecked(), false);
      await combo().press("Enter");
      assert.equal(await lens().inputValue(), "47");
      await button("Inspect OpenStreetMap").click();
      assert.equal(await detail("Settlement outlines").isChecked(), true);
      assert.equal(await detail("Village names").isChecked(), false);
      assert.equal(await opacity().inputValue(), "63");
      await button("Close layer details").click();
    }
    await button("2D").click();
    await combo().waitFor({ state: "detached" });
    await verifyWildfireLabels(page, archiveOrigin);
    assert.deepEqual(errors, []);
    console.log("Verified named 3D views, camera recall after restart, updates and deletion.");
  } finally {
    await stop();
    await rm(directory, { recursive: true, force: true });
  }
}
