// Layer shortcuts are local browser preferences. Use the approved region without changing the saved selection.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const readOnly = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "post = server.Handler.do_POST; server.Handler.do_POST = lambda self: post(self) if self.path in ('/api/eco/fog-plan','/api/eco/fog-profile','/api/eco/fog-timeline','/api/eco/fog-ecology','/api/eco/atmosphere-profile','/api/eco/pixels') else self.send_error(405)",
  "import threading",
  "app = server.open_server(0, server.data_directory().resolve(), server.ROOT / 'dist', False)",
  "get = server.Handler.do_GET",
  "server.Handler.do_GET = lambda self: (self.json(200,{}), app.shutdown()) if self.path == '/stop-test' else get(self)",
  "print(f'http://127.0.0.1:{app.server_port}', flush=True)",
  "timer = threading.Timer(160, app.shutdown)", "timer.daemon = True", "timer.start()",
  "app.serve_forever()",
].join("; ");
const server = spawn(python, ["-B", "-c", readOnly, "--port", "0"], {
  stdio: ["pipe", "pipe", "inherit"], windowsHide: true,
});
let browser,home;
try {
  const ready = await Promise.race([once(server.stdout, "data"), sleep(10000, null, { ref: false })]);
  home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home, "Test server did not start");
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: "block" });
  const errors = [];
  page.on("pageerror", e => {errors.push(e.message); console.error(e.message,e.stack)});
  await page.route("**/*", route => {
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (url.startsWith(home + "/") && (route.request().method() === "GET" || ["/api/eco/fog-plan","/api/eco/fog-profile","/api/eco/fog-timeline","/api/eco/fog-ecology","/api/eco/atmosphere-profile","/api/eco/pixels"].includes(new URL(url).pathname))) return route.continue();
    return route.abort();
  });
  const sidebar = page.locator(".sidebar");
  const row = id => sidebar.locator('.field-row[data-layer-id="' + id + '"]');
  const search = sidebar.getByRole("searchbox", { name: "Search layers" });
  page.setDefaultTimeout(30000);
  await page.goto(home + "/?area=andarax");
  await search.fill("fog");
  const plan = page.waitForResponse(r => r.url().endsWith("/fog-plan") && r.status() === 200);
  const januaryTiles = [];
  page.on("response", response => {
    if (response.status() === 200 && /\/fog-h2-.*-all-frequency-20210101-20210131-/.test(response.url())) {
      januaryTiles.push(response);
    }
  });
  await row("fog-all").locator(".layer-button").click();
  const state = await (await plan).json();
  assert.equal(await page.getByLabel("Historical weather source",{exact:true}).inputValue(),"cerra");
  if (!state.history.ready) await page.getByTestId("display-date").filter({hasText:"Prepare CERRA"}).waitFor();
  if (state.history.partial) {
    await page.getByTestId("display-date").filter({hasText:"January 2021"}).waitFor();
    await page.getByTestId("capture-note").filter({hasText:"Partial CERRA"}).waitFor();
    for (let i=0; i<100 && !januaryTiles.length; i++) await sleep(100);
    assert.ok(januaryTiles.length, "No January CERRA tiles returned");
    const sizes = await Promise.all(januaryTiles.map(async tile => (await tile.body()).length));
    assert.ok(Math.max(...sizes) > 400, "Expected a non-empty image on the January map");
    console.log("January 2021 is on the partial timeline with a rendered tile of",Math.max(...sizes),"bytes.");
  }
  await page.locator(".fx-summary").click();
  const preparation = page.getByRole("region", {name:"Fog data and preparation"});
  await preparation.getByText("Shared weather archive", {exact:false}).first().waitFor();
  if (state.cerra.progress && state.job.state === "running") {
    const steps = preparation.getByRole("region", {name:"CERRA download steps"});
    await steps.getByText(/parts saved/).waitFor();
    assert.ok([4,5].includes(await steps.locator("li").count()));
  }
  await preparation.getByRole("button",{name:"Close fog data"}).click();
  if (state.history.ready) {
    const reading = page.waitForResponse(r=>r.url().endsWith("/fog-timeline"),{timeout:90000});
    await sidebar.getByRole("button",{name:"Open analysis",exact:true}).click();
    await page.locator(".af-tasks").getByRole("button",{name:"Fog profile",exact:true}).click();
    const response = await reading;
    const timeline = await response.json();
    assert.ok(response.ok(),timeline.error);
    assert.ok(timeline.cells>1 && timeline.valid.length>=743);
    const panel = page.locator(".ft-history");
    const plot = panel.locator(".ft-plot svg");
    await plot.waitFor();
    await panel.getByRole("button",{name:"Show frequency by hour of day"}).click();
    await panel.getByLabel("Fog season").selectOption("winter");
    await page.waitForFunction(()=>document.querySelectorAll(".ft-plot .ft-bar, .ft-plot .ft-missing").length===24);
    assert.equal(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
    if (process.env.FOG_CHART_PREVIEW) await panel.screenshot({path:process.env.FOG_CHART_PREVIEW});
    await plot.press("Home");
    await plot.press("ArrowRight");
    assert.equal(await plot.getAttribute("aria-valuenow"),"1");
    if (state.history.partial) {
      await page.getByLabel("Fog time step",{exact:true}).selectOption("day");
      await panel.getByLabel("Fog time grouping").selectOption("day");
      await plot.press("Home");
      await plot.press("ArrowRight");
      await plot.press("Enter");
      await page.getByTestId("display-date").filter({hasText:"2021-01-02"}).waitFor();
      await page.getByLabel("Fog time step",{exact:true}).selectOption("month");
    }
    console.log("Verified winter hour-of-day bars across",timeline.cells,"cells.");
    const toolbar = name=>page.getByRole("button",{name,exact:true});
    const slot = letter=>page.getByLabel("Fog timeline location "+letter,{exact:true});
    const ids = await slot("A").locator('option[value^="probe-"]').evaluateAll(list=>list.map(option=>option.value));
    if (ids.length>=2) {
      const chooseProbe = async index=>{
        await toolbar("Probes & Regions").click();
        await page.locator('.map-note-pick[aria-label^="Select probe "]').nth(index).click();
      };
      await chooseProbe(0);
      assert.equal(await slot("A").inputValue(),ids[0]);
      await slot("B").selectOption(ids[1]);
      await chooseProbe(1);
      assert.equal(await slot("A").inputValue(),ids[0],"Comparing two sites freezes A");
      assert.equal(await slot("B").inputValue(),ids[1]);
      await toolbar("Use selection for fog timeline A").click();
      assert.equal(await slot("A").inputValue(),ids[1]);
      await slot("B").selectOption("");
      await toolbar("Clear selected location").click();
      await toolbar("Link fog timeline A to toolbar selection").click();
      assert.equal(await slot("A").inputValue(),"all");
      console.log("Verified linked fog timeline and independent comparison sites.");
    }
    await page.locator(".eco-dock-tabs button[aria-label^=Close]").click();
  }
  const tile = page.waitForResponse(r => /\/fog-[0-9a-f]{12}-/.test(r.url()) && r.status() === 200);
  const pick = (name, value) => page.getByLabel(name,{exact:true}).selectOption(value);
  await pick("Historical weather source","legacy");
  await tile;
  await page.getByTestId("display-date").filter({hasText:"January"}).waitFor();
  await pick("Fog perspective","daily");
  await pick("Daily cycle month","7");
  await page.getByText("00:00 UTC · July",{exact:true}).waitFor();
  await page.getByRole("button",{name:"Play",exact:true}).click();
  await page.waitForFunction(() => /^[0-2][1-9]:00 UTC/.test(document.querySelector('[data-testid="display-date"]')?.innerText));
  const map = page.locator(".maps");
  const clickSite = async () => {
    const box = await map.boundingBox();
    const response = page.waitForResponse(r=>r.url().endsWith("/fog-profile"));
    await page.mouse.click(box.x+box.width*.48,box.y+box.height*.49);
    assert.ok((await (await response).json()).validHours > 43000);
  };
  await clickSite();
  const dock = page.locator(".eco-dock");
  await dock.getByRole("button",{name:"Place B"}).click();
  await clickSite();
  await page.locator(".fog-location").nth(1).waitFor();
  for (const name of ["Hours","Month × hour","Wind rose"]) {
    await dock.getByRole("button",{name,exact:true}).click();
    await dock.locator("svg[role=img],svg[tabindex]").first().waitFor();
  }
  const summer = page.waitForResponse(r=>r.url().endsWith("/fog-ecology"));
  await dock.getByRole("button",{name:"Years & ecology"}).click();
  assert.equal((await (await summer).json()).years.length,5);
  for(const [width,height] of [[1366,768],[1080,1920],[390,844]]) {
    await page.setViewportSize({width,height});
    await sleep(350);
    assert.ok((await map.boundingBox()).height > 100);
    assert.equal(await page.evaluate(()=>document.body.scrollWidth <= innerWidth), true);
  }
  await page.setViewportSize({width:1440,height:900});
  await pick("Fog perspective","history");
  await pick("Fog time step","hour");
  await pick("Fog quantity","immersion");
  await page.getByLabel("Cloud base",{exact:true}).fill("1200");
  await page.getByText("1200–1500 m",{exact:true}).waitFor();
  await pick("Historical weather source","cerra");
  await page.getByText("Shared weather archive",{exact:false}).first().waitFor();
  await page.getByRole("button",{name:"48 h forecast",exact:true}).click();
  const region = page.getByLabel("Fog study region",{exact:true});
  await region.waitFor();
  if (await region.locator("option").count()>1) {
    await region.selectOption({index:1});
    await page.getByRole("button",{name:/^Get 48 h forecast|Refresh 48 h forecast|Preparing…/}).waitFor();
    await page.getByRole("button",{name:"Close fog data"}).click();
    await page.getByRole("button",{name:"Fit region",exact:true}).waitFor();
  }
  await page.getByRole("button",{name:"History",exact:true}).click();
  assert.equal(await page.getByLabel("Historical weather source",{exact:true}).inputValue(),"cerra");
  await pick("Historical weather source","legacy");
  if (state.history.ready) {
    const show = async (id, name, key) => {
      await search.fill(name);
      const tile = page.waitForResponse(r => r.url().includes("/fog-a2-") && r.url().includes(key));
      await row(id).locator(".layer-button").click();
      assert.equal((await tile).status(),200);
      await page.getByRole("region",{name:"Atmosphere controls"}).waitFor();
    };
    const read = async (view,action) => {
      const response = page.waitForResponse(r => r.url().endsWith("/atmosphere-profile") &&
        r.request().postDataJSON().view === view, {timeout:60000});
      await action();
      const result = await (await response).json();
      assert.ok((await response).ok(),JSON.stringify(result).slice(0,250));
      return result;
    };
    await show("cerra-temp","Air temperature","-temp-2-grid-mean-");
    const profile = await read("vertical",()=>page.locator(".atm-profile").click());
    assert.equal(profile.vertical.length,7);
    assert.ok(Number.isFinite(profile.vertical[0].temp));
    const plot = page.locator(".atmosphere-profile");
    await plot.locator(".ap-line").first().waitFor();
    const place = page.getByLabel("Atmosphere location A",{exact:true});
    const probe = place.locator('option[value^="probe-"]').first();
    if (await probe.count()) {
      const selected = await probe.getAttribute("value");
      const point = await read("vertical",()=>place.selectOption(selected));
      assert.equal(point.cells,1);
      const months = await read("series",()=>plot.getByRole("button",{name:"Time series"}).click());
      assert.ok(months.series.length);
      assert.ok(Math.abs(months.series[0].mean-point.vertical[0].temp) < 0.001);
      const joined = await read("ecology",()=>plot.getByRole("button",{name:"Ecology"}).click());
      assert.equal(joined.ecology[0].date,months.series[0].date);
    }
    await show("cerra-vpd","Vapour pressure deficit","-vpd-2-terrain-mean-");
    const decimal = page.waitForResponse(r=>r.url().includes("-vpd-2-terrain-above-1.5-"));
    await pick("Atmosphere statistic","above");
    assert.equal((await decimal).status(),200);
    console.log("Passed local CERRA weather tiles, atmosphere profiles and terrain thresholds.");
  }
  assert.deepEqual(errors,[]);
  console.log("Passed fog playback, two-site profiles, charts, ecology, screen sizes and cloud simulation.");
} catch (error) {
  console.error(error);
  process.exitCode = 1;
} finally {
  const closed = once(server, "exit");
  if (home) await fetch(home + "/stop-test");
  await Promise.race([browser?.close(), sleep(4000)]);
  if (server.exitCode == null) await Promise.race([closed,sleep(4000)]);
}
// Edge may leave background handles open in Node on Windows.
process.exit(process.exitCode ?? 0);
