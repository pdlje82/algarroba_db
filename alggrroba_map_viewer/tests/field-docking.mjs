// Exercise both dock handles on a local archive with writes and remote requests disabled.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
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
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, hasTouch: true, serviceWorkers: "block" });
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (url.startsWith(home + "/") && route.request().method() === "GET") return route.continue();
    return route.abort();
  });
  await page.goto(home + "/?area=andarax");
  const button = name => page.getByRole("button", { name, exact: true });
  const layers = "Move map layers", details = "Move layer details";
  const workspace = page.locator(".workspace.eco-workspace");
  async function layout(library, inspector) {
    await workspace.locator(`.field-library[data-dock="${library}"]`).waitFor();
    await workspace.locator(`.field-inspector[data-dock="${inspector}"]`).waitFor();
    const [list, view, info] = await workspace.evaluate(el =>
      [".field-library", ".viewer", ".field-inspector"].map(s => el.querySelector(s).getBoundingClientRect().toJSON()));
    assert.ok(library === "left" ? list.right <= view.left + 1 : list.bottom <= view.top + 1, library);
    assert.ok(inspector === "right" ? view.right <= info.left + 1 : view.bottom <= info.top + 1, inspector);
    assert.ok(view.width >= 300 && view.height >= 250, JSON.stringify(view));
  }
  async function drag(handle, edge, cancel = false) {
    const { x, y, width, height } = await workspace.boundingBox();
    const toX = edge === "left" ? 16 : edge === "right" ? width - 16 : width / 2;
    const toY = edge === "top" ? 16 : edge === "bottom" ? height - 16 : height / 2;
    await button(handle).hover();
    await page.mouse.down();
    await page.mouse.move(x + toX, y + toY, { steps: 10 });
    if (cancel) await page.keyboard.press("Escape");
    await page.mouse.up();
  }
  async function automatic(handle) {
    await button(handle).click();
    await button("Automatic").click();
  }
  await layout("left", "right");
  const canvas = await workspace.locator(".maplibregl-canvas").first().elementHandle();
  await drag(layers, "top");
  await layout("top", "right");
  await drag(details, "bottom", true);
  await layout("top", "right");
  await drag(details, "bottom");
  await layout("top", "bottom");
  await page.setViewportSize({ width: 1366, height: 768 });
  await layout("top", "bottom");
  assert.ok(await page.locator(".viewer").evaluate(el => el.scrollHeight <= el.clientHeight + 1),
    "keep the timeline visible with both horizontal panels open");
  await drag(layers, "centre");
  await layout("top", "bottom");
  await drag(layers, "left");
  await layout("left", "bottom");
  await button("Collapse map layers").click();
  await button("Collapse details").click();
  await button("Map layers").click();
  await button("Layer details").click();
  await layout("left", "bottom");
  assert.ok(await canvas.evaluate(el => el.isConnected), "keep the map mounted while docking");

  await page.reload();
  await layout("left", "bottom");
  await page.setViewportSize({ width: 1080, height: 1920 });
  await layout("left", "bottom");
  await drag(details, "right");
  await layout("left", "right");
  await automatic(layers);
  await layout("top", "right");
  await automatic(details);
  await layout("top", "bottom");
  await page.setViewportSize({ width: 1440, height: 900 });
  await layout("left", "right");

  // Touch input on a phone, including switching between two opposing side drawers.
  await page.setViewportSize({ width: 390, height: 844 });
  await layout("top", "bottom");
  const cdp = await page.context().newCDPSession(page);
  async function touchDrag(name, x, y, steps) {
    const b = await button(name).boundingBox();
    const send = (type, touchPoints) => cdp.send("Input.dispatchTouchEvent", { type, touchPoints });
    const start = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
    await send("touchStart", [start]);
    for (let i = 1; i <= steps; i++) {
      await send("touchMove", [{ x: start.x + (x-start.x)*i/steps, y: start.y + (y-start.y)*i/steps }]);
      if (steps > 1) await sleep(20);
    }
    await page.locator(".dock-preview [data-active=true]").waitFor();
    await send("touchEnd", []);
  }
  await touchDrag(layers, 10, 410, 8);
  await page.locator('.field-library[data-dock=left]').waitFor();
  await touchDrag(details, 380, 420, 1);
  await page.locator('.field-inspector[data-dock=right][data-collapsed=false]').waitFor();
  await button("Map layers").tap();
  await page.locator('.field-library[data-dock=left][data-collapsed=false]').waitFor();
  await button(layers).tap();
  await button("Top").tap();
  await button(details).press("Enter");
  await button("Bottom").press("Enter");
  await layout("top", "bottom");
  await cdp.detach();
  assert.deepEqual(errors, []);
  console.log("All docking layouts, mouse, touch, keyboard, cancellation, reload, collapse and rotation passed.");
} finally {
  server.kill();
  await browser?.close();
}
