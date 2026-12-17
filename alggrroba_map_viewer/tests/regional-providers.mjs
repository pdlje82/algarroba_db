// Read-only viewer with simulated transient status failures and a running monthly import.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { once } from "node:events";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const ids = JSON.parse(execFileSync(python, ["-B", "-c",
  "import json, regional_runtime; print(json.dumps(regional_runtime.APPROVED))"], { windowsHide: true }));
const readOnly = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "server.Handler.do_POST = lambda self: self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", readOnly, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
let browser;
try {
  const ready = await Promise.race([once(server.stdout, "data"), sleep(10000, null, { ref: false })]);
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home, "Test server did not start");
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: "block" });
  const errors = [];
  page.setDefaultTimeout(15000);
  page.on("pageerror", e => errors.push(e.message));
  let outage = true;
  let confirmed = null;
  const row = { image: 0, catalogue: 0, active: 0, cooldown: {}, errors: 0, fallbacks: 0, bytesReceived: 0 };
  const status = {
    state: "running", job: "monthly", ids, stage: "Finding HLS acquisitions", total: 1, done: 0,
    pendingCount: 1, pending: [{ municipality: "Adra", block: "mainland", first: "2022-01-01",
      last: "2022-12-31", reason: "qa_radsat unavailable" }],
    batchProgress: { ready: 293, total: 1344, reused: 291 },
    providerAccess: { nasa: true, usgs: false }, providers: [
      { ...row, id: "microsoft", name: "Microsoft Planetary Computer", errors: 1,
        lastOperation: "catalogue", lastError: "HTTP 429", cooldown: { catalogue: 102 } },
      { ...row, id: "nasa", name: "NASA Earthdata", active: 1, image: 4, fallbacks: 2,
        bytesReceived: 4194304, bytesPerSecond: 1048576 },
      { ...row, id: "usgs", name: "USGS Landsat" },
    ],
  };
  await page.route("**/*", route => {
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (url === home + "/api/eco/regional-status") return outage
      ? route.fulfill({ status: 503, json: { error: "Busy" } }) : route.fulfill({ json: status });
    if (url === home + "/api/eco/regional-plan") {
      const request = route.request().postDataJSON();
      const limit = (request.limitGB ?? 100) * 1e9;
      return route.fulfill({ json: { steps: ["Survey interval"], jobs: request.jobs, limit,
        used: 95e9, free: 320e9, reserve: 50e9, transfer: 25e9, retained: 9e9, working: 3e9,
        storedLimitGB: 100, limitsGB: [100, 150, 200], blocked: limit < 107e9 ? "Regional limit reached" : null } });
    }
    if (url === home + "/api/eco/regional-start") {
      confirmed = route.request().postDataJSON();
      return route.fulfill({ json: status });
    }
    if (url.startsWith(home + "/") && route.request().method() === "GET") return route.continue();
    return route.abort();
  });
  await page.goto(home + "/?area=andarax");
  await page.getByRole("button", { name: "Open analysis", exact: true }).click();
  await page.locator(".eco-dock").getByRole("button", { name: "Regional data", exact: true }).click();
  await page.getByText(/Progress unavailable/).waitFor();
  outage = false;
  const panel = page.locator(".provider-list");
  await panel.waitFor();
  assert.ok(await page.getByLabel("Regional product").isDisabled());
  assert.equal(await page.getByLabel("Regional product").inputValue(), "monthly");
  assert.match(await page.locator(".regional-batches").innerText(), /291 reused/);
  status.mainlandProgress = {ready:279, total:1323, blocks:63};
  const mainland = page.getByRole("progressbar", { name: "Mainland source batches saved" });
  await mainland.waitFor();
  assert.equal(await mainland.getAttribute("value"), "279");
  assert.equal(await mainland.getAttribute("max"), "1323");
  assert.match(await page.locator(".regional-batches").innerText(), /63 blocks.*Alborán excluded/);
  assert.doesNotMatch(await page.locator(".regional-batches").innerText(), /291 reused/);
  delete status.mainlandProgress;
  assert.match(await panel.innerText(), /2 alternate reads/);
  assert.match(await panel.innerText(), /Catalogue only/);
  assert.match(await panel.innerText(), /Receiving/);
  await page.locator(".regional-pending summary").click();
  await page.getByText(/The saturation mask/).waitFor();
  await panel.locator("summary").last().click();
  assert.ok((await panel.innerText()).includes("%LOCALAPPDATA%\\Algarroba\\usgs-m2m.json"));
  await panel.locator("summary").first().click();
  await panel.getByText(/Paused catalogue requests/).waitFor();
  assert.match(await panel.innerText(), /HTTP 429/);
  status.providers[0].cooldown = {};
  await panel.getByText(/Paused catalogue requests/).waitFor({ state: "hidden" });
  assert.match(await panel.innerText(), /HTTP 429/);
  Object.assign(status, { job: "sentinel-2", first: "2019-01-15", through: "2019-01-22",
    pendingCount: 0, pending: [], batchProgress: null, stage: "Reading original Sentinel-2 imagery" });
  await page.getByText("Reading original Sentinel-2 imagery", { exact: true }).waitFor();
  assert.equal(await page.getByLabel("Regional product").inputValue(), "sentinel-2");
  assert.equal(await page.getByLabel("Preparation municipalities").inputValue(), "active");
  assert.deepEqual(await page.locator('.eco-preparation input[type="date"]').evaluateAll(
    inputs => inputs.map(input => input.value)), [status.first, status.through]);
  status.state = "paused";
  await page.getByText("Regional limit reached").waitFor();
  assert.ok(await page.getByRole("button", { name: "Confirm and resume" }).isDisabled());
  await page.getByLabel("Regional storage allowance").selectOption("150");
  const save = page.getByRole("button", { name: "Save allowance and prepare" });
  await save.waitFor();
  assert.equal(confirmed, null);
  await save.click();
  await page.getByText("Regional limit reached").waitFor();
  assert.deepEqual(confirmed, { ids, jobs: ["sentinel-2"], first: status.first, through: status.through,
    confirmed: ["sentinel-2"], limitGB: 150, confirmLimitGB: 150 });
  assert.deepEqual(errors, []);
  console.log("Regional provider status recovered, showed reuse, cooldown and alternate reads, and refreshed in place.");
} finally {
  server.kill();
  await browser?.close();
}
