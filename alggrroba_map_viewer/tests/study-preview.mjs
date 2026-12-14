// Production build, temporary archive. No satellite or user data is needed.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, mkdir, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright";

const directory = await mkdtemp(join(tmpdir(), "municipality-preview-"));
const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const snapshot = JSON.parse(await readFile("src/study-boundaries.json", "utf8"));
let server, browser;
async function launch() {
  server = spawn(python, ["-B", "server.py", "--data-dir", directory, "--port", "0"],
    { windowsHide: true, stdio: ["ignore", "pipe", "inherit"] });
  const [line] = await once(server.stdout, "data", { signal: AbortSignal.timeout(10000) });
  return String(line).match(/http:\/\/127\.0\.0\.1:\d+/)[0];
}
async function stop() {
  const end = once(server, "exit");
  server.kill();
  await end;
  server = null;
}
try {
  let home = await launch();
  await mkdir("test-results", { recursive: true });
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(7500);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", async route => {
    const req = route.request();
    if (!req.url().startsWith(home + "/")) return route.abort();
    if (req.method() === "POST") assert.equal(req.url(), home + "/api/study-area");
    if (req.url().endsWith("/api/study-area") && req.method() === "GET") {
      const result = await route.fetch();
      return route.fulfill({ json: { ...await result.json(), boundaryKey: snapshot.boundaryKey, hasMonthly: true } });
    }
    await route.continue();
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const check = name => page.getByRole("checkbox", { name, exact: true });
  const dialog = page.getByRole("dialog");
  const count = async n => dialog.getByTestId("study-count").filter({hasText:new RegExp("^" + n + " of ")}).waitFor();
  const open = async n => {
    await page.goto(home);
    await button("Study area").click();
    await count(n);
  };
  await open(72);
  await dialog.getByText("991.2 km²", { exact: true }).waitFor();
  await page.mouse.move(1, 1);
  await page.screenshot({path:"test-results/study-preview.png"});
  await button("Isla de Alborán ↗").click();
  await dialog.locator(".study-canvas svg").evaluate(svg => {
    const box = svg.getBoundingClientRect();
    const land = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    if (land?.dataset.name !== "Almería") throw Error("The island shortcut must reach Almería.");
  });
  await button("Reset preview view").click();
  const almeria = check("Almería");
  await check("Monthly NDVI footprint").uncheck();
  await check("Names").uncheck();
  await button("Clear").click();
  await count(0);
  const query = dialog.getByRole("searchbox");
  await query.fill("almeria");
  await almeria.check();
  await count(1);
  await query.clear();
  await button("Zoom to Tabernas").click();
  const tabernas = dialog.locator('path[data-name="Tabernas"]');
  await tabernas.click();
  await count(2);
  assert.ok(await check("Tabernas").isChecked());
  await button("Fit selection").click();
  const box = await dialog.locator(".study-canvas").boundingBox();
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 75, y + 34, { steps: 4 });
  await page.mouse.up();
  await count(2);
  await dialog.getByText("Saved selections (0)").click();
  await button("Save current selection…").click();
  await page.getByLabel("Selection name").fill("First pilot");
  await button("Save").click();
  await button("Rename First pilot").click();
  await page.getByLabel("Selection name").fill("Two municipalities");
  await button("Save").click();
  await button("Load Two municipalities").waitFor();
  await button("Select all").click();
  await count(119);
  await button("Clear").click();
  await button("Done").click();
  await dialog.waitFor({state:"hidden"});
  await page.goto("about:blank");
  await stop();
  home = await launch();
  await open(0);
  await dialog.getByText("Saved selections (1)").click();
  await button("Load Two municipalities").click();
  await count(2);
  assert.ok(await almeria.isChecked());
  assert.ok(await check("Tabernas").isChecked());
  await check("Selected only").check();
  assert.equal(await dialog.locator(".study-row").count(), 2);
  await dialog.getByText("Saved selections (1)").click();
  await button("Delete Two municipalities").click();
  await button("Delete").click();
  await button("Proposal (72)").click();
  await count(72);
  await button("Done").click();
  await open(72);
  await dialog.getByText("Saved selections (0)").waitFor();
  for (const [width, height] of [[1280,720],[820,740],[390,844]]) {
    await page.setViewportSize({width,height});
    await page.waitForTimeout(140);
    assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
    await page.screenshot({path:"test-results/study-" + width + ".png"});
  }
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  assert.deepEqual(errors, []);
  console.log("Municipality preview verified across restart, map, checklist, saved selections and three viewport sizes.");
} finally {
  await browser?.close();
  if (server) await stop();
  await rm(directory, { recursive:true, force:true, maxRetries:3 });
}
