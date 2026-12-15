// Run node tests/calculated-layer-browser.mjs after building the viewer with the
// Andarax pilot prepared. Use real local rasters but no personal notes or writes.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const reads = ["/api/eco/pixels", "/api/eco/tree-preview", "/api/eco/preview"];
const point = [-2.5902414, 36.937647];
const fixture = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "probe = dict(type='Feature', id='qa', properties=dict(name='Plantabosques'), geometry=dict(type='Point',coordinates=" + JSON.stringify(point) + "))",
  "server.read_notes = lambda root: dict(type='FeatureCollection', features=[probe])",
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path in " + JSON.stringify(reads) + " else self.send_error(405)",
  "server.main()",
].join("; ");
// Port 0 keeps this process separate from the desktop's update worker.
const server = spawn(python, ["-B", "-c", fixture, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
let browser, page;
try {
  const [ready] = await once(server.stdout, "data", { signal: AbortSignal.timeout(15000) });
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  await mkdir("test-results", { recursive: true });
  browser = await chromium.launch({ channel: "msedge", headless: true });
  page = await browser.newPage({ viewport: { width: 1540, height: 980 }, serviceWorkers: "block" });
  page.setDefaultTimeout(30000);
  const errors = [], plans = [], previews = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => {
    if (r.status() >= 400) errors.push(r.status() + " " + r.url());
  });
  await page.route("**/*", route => {
    const req = route.request(), url = req.url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home + "/")) return route.abort();
    if (req.method() !== "GET") {
      const path = new URL(url).pathname;
      if (req.method() !== "POST" || !reads.includes(path)) {
        errors.push("Blocked unexpected " + req.method() + " " + path);
        return route.abort();
      }
      if (path === "/api/eco/tree-preview") previews.push(req.postDataJSON());
      if (path === "/api/eco/preview") plans.push(req.postDataJSON());
    }
    return route.continue();
  });
  const button = (name, scope = page) => scope.getByRole("button", { name, exact: true });
  const vegetation = page.getByRole("tab", { name: "Vegetation", exact: true });
  const dock = page.getByRole("region", { name: "Analysis", exact: true });
  const editor = page.getByRole("region", { name: "Layer editor", exact: true });
  const control = name => editor.getByLabel(name, { exact: true });
  const toggle = name => editor.getByRole("checkbox", { name, exact: true });
  const height = toggle("Vegetation height"), strict = toggle("Require all selected inputs");
  const score = value => editor.getByTestId("model-score").filter({ hasText: value }).waitFor();
  async function edit() {
    await vegetation.click();
    assert.equal(await page.getByText("Advanced analysis", { exact: true }).count(), 0);
    await button("Pin Tree evidence score details").click();
    await button("Edit model", page.getByRole("dialog")).click();
    await editor.waitFor();
  }
  async function atProbe() {
    await control("Preview year").selectOption("2020");
    await control("Preview location").selectOption({ label: "Plantabosques · Probe" });
  }

  await page.goto(home + "/?area=andarax");
  await edit();
  await button("Reset", editor).click();
  await atProbe();
  await score("63.3");
  await editor.getByRole("img", {name:"Draft preview"}).waitFor();
  await control("Compare configuration").selectOption("preset:1");
  await editor.getByRole("img", {name:/Structure only.*preview/}).waitFor();
  const requests = previews.length;
  assert.ok(previews.some(p => p.year === 2020 && p.point?.every((v, i) => v === point[i])));
  assert.ok(previews.some(p => p.year === 2020 && p.bounds?.length === 4));
  await page.screenshot({ path: "test-results/calculated-layer-editor.png" });
  await control("Vegetation height weight").fill("20");
  await score("59.3");
  await height.uncheck();
  await score("47.6");
  assert.equal(previews.length, requests, "Weights and side-by-side previews reuse local cells");
  await height.check();
  assert.equal(await control("Vegetation height weight").inputValue(), "20");
  await height.uncheck();
  await strict.check();
  await score("47.6");
  await control("Preview output").selectOption("quality");
  await editor.getByRole("img", {name:/Structure only.*preview/}).waitFor();
  await control("Preview output").selectOption("score");
  assert.deepEqual(plans, [], "Draft changes must stay local");
  await control("Experiment name").fill("No height");
  await button("Save", editor).click();
  await button("Update", editor).waitFor();
  await page.reload();
  await edit();
  assert.equal(await control("Experiment name").inputValue(), "No height");
  assert.equal(await height.isChecked(), false);
  assert.equal(await strict.isChecked(), true);
  await atProbe();
  await score("47.6");

  await button("Review samples", dock).click();
  await dock.locator(".eco-review").waitFor();
  await edit();
  await button("Recalculate map", editor).click();
  await dock.getByText("Preparation preview", { exact: true }).waitFor();
  const plan = plans.at(-1);
  assert.deepEqual(plan.jobs, ["trees"]);
  assert.equal(plan.weights.height, 0);
  assert.equal(plan.requireAll, true);
  await button("Confirm and prepare", dock).waitFor();
  await edit();
  await button("Delete", editor).click();
  assert.equal(await control("Model configuration").getByRole("option", { name: "No height" }).count(), 0);
  assert.deepEqual(errors, []);
  console.log("Verified real 2020 tree inputs, live weights, strict saved settings, review and read-only rebuild preview.");
} catch (error) {
  if (page) {
    console.error((await page.locator(".eco-dock").innerText({ timeout: 2000 }).catch(() => "")).slice(-1800));
    await page.screenshot({ path: "test-results/calculated-layer-error.png", timeout: 3000 }).catch(() => {});
  }
  throw error;
} finally {
  server.kill();
  await Promise.race([browser?.close(), sleep(6000, null, { ref: false })]);
  assert.ok(!browser?.isConnected(), "Edge should have disconnected");
}
setTimeout(() => process.exit(process.exitCode ?? 0), 1000).unref();
