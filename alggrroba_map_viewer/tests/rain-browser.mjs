// Launched only by tests/rain-browser.py against an isolated copy of the prepared archive.
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const origin = process.argv[2];
assert.match(origin || "", /^http:\/\/127\.0\.0\.1:\d+$/);
const manifest = () => fetch(origin + "/api/archives/andarax").then(r => r.json());
const initial = await manifest();
assert.equal(initial.subtitle, "Rainfall browser fixture");
const browser = await chromium.launch({ channel: "msedge", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.setDefaultTimeout(25000);
const failures = [];
const posts = [];
const tiles = new Set();
const picker = page.getByLabel("Rainfall map", { exact: true });
const button = name => page.locator(".rain-tools").getByRole("button", { name, exact: true });
const show = id => picker.selectOption("eco-rain-" + id);
const open = () => button("Months & years").click();
const snapshot = name => page.screenshot({path: "test-results/rain-" + name + ".png"});
try {
  await mkdir("test-results", { recursive: true });
  await page.route("**/*", route => {
    const url = route.request().url();
    if (!url.startsWith(origin + "/") && !/^(data:|blob:)/.test(url)) return route.abort();
    if (route.request().method() === "POST") {
      if (!/\/api\/eco\/(start|preview)$/.test(url)) return route.abort();
      if (url.endsWith("/start")) posts.push(route.request().postDataJSON());
    }
    return route.continue();
  });
  page.on("pageerror", e => failures.push(e.message));
  page.on("response", r => {
    if (r.status() >= 400) failures.push(r.status() + " " + r.url());
    if (r.url().includes("/tiles/") && r.status() === 200) tiles.add(r.url());
  });
  await page.goto(origin + "/?area=andarax");
  await picker.waitFor();
  await show("anomaly");
  await show("summer");
  await page.getByTestId("display-date").filter({hasText:"Jun–Aug"}).waitFor();
  await show("trend");
  await page.locator(".rain-tools").getByText(/mm per decade/).waitFor();
  await open();
  await page.getByLabel("Rainfall cycle").selectOption("winter");
  await button("Jan").click();
  await page.getByLabel("Rainfall result").selectOption("eco-rain-difference");
  await page.getByLabel("B · Later first year").selectOption("2009");
  await page.locator(".rain-form").getByRole("alert").filter({hasText:"earlier"}).waitFor();
  assert.ok(await button("Calculate & view").isDisabled());
  await page.getByLabel("B · Later first year").selectOption("2019");
  await page.getByLabel("Trend first year").selectOption("2011");
  await page.locator(".rain-form").getByText(/No download/).waitFor();
  await snapshot("settings");
  await button("Calculate & view").click();
  await page.waitForFunction(() => document.querySelector('[aria-label="Rainfall map"]')?.value === "eco-rain-difference",
    null, {timeout: 75000});
  assert.equal(posts.length, 1);
  assert.deepEqual(posts[0].rain.months, [12, 2]);
  const result = await manifest();
  assert.deepEqual(result.eco.rain.months, [12, 2]);
  assert.deepEqual(result.eco.rain.trendYears, [2011, 2026]);
  assert.deepEqual(result.eco.rain.periodB, [2019, 2026]);
  const layer = (m, id) => m.layers.find(item => item.id === "eco-rain" + id);
  assert.deepEqual(layer(result, "").frames, layer(initial, "").frames);
  assert.notEqual(layer(result, "-trend").frames[0].asset, layer(initial, "-trend").frames[0].asset);
  assert.equal(layer(result, "-difference").frames[0].values.bands.length, 3);
  assert.equal(layer(result, "-trend").frames[0].values.bands.length, 4);
  await page.getByTestId("display-date").filter({hasText:"2019–2026"}).waitFor();
  await snapshot("difference");
  await show("custom");
  await page.getByTestId("display-date").filter({hasText:"Dec, Feb"}).waitFor();
  await show("confidence");
  await page.getByTestId("display-date").filter({hasText:"2011–2026"}).waitFor();
  await snapshot("confidence");
  assert.ok([...tiles].some(url => url.includes("/eco-rain-confidence-")));
  assert.deepEqual(failures, []);
  console.log("Verified complete seasons, rainfall comparison, custom cross-year months, trend and confidence on an isolated archive.");
} finally {
  await page.close();
  await browser.close();
}
