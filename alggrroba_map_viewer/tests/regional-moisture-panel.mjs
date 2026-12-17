// Exercise the actual React controls with no app server, map files or network.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { chromium } from "playwright";

const bundle = await build({
  write:false, bundle:true, format:"iife", define:{"process.env.NODE_ENV":'"production"'},
  stdin:{loader:"jsx", resolveDir:process.cwd(), contents:`
    import React from "react";
    import { createRoot } from "react-dom/client";
    import { RegionalPreparation } from "./src/regional-preparation.jsx";

    const region = {ids:["east","west"], pilot:["other"],
      municipalities:[{id:"east", name:"East"}, {id:"west", name:"West"}]};
    const source = {first:"2019-08-03", through:"2021-08-30", next:"2020-02-20"};
    const layers = [{id:"ndmi", regionalMoisture:{source, dates:8}}];
    const root = createRoot(document.querySelector("main"));
    window.mount = job => root.render(<RegionalPreparation key={job}
      manifest={{regional:region,layers}} preparation={{regionalJob:job}} token="test"
      fire={{allFeatures:[]}}/>);
  `},
});
const browser = await chromium.launch({channel:"msedge", headless:true});
try {
  const page = await browser.newPage({offline:true});
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.setContent("<main></main>");
  await page.evaluate(() => {
    const timeout = window.setTimeout;
    window.setTimeout = (fn, delay, ...args) => timeout(fn, delay === 1800 ? 130 : delay, ...args);
    window.jobs = {job:"monthly", ids:["east","west"], state:"running", stage:"Monthly progress",
      done:4, total:11, providers:[], moisture:{state:"idle"}};
    window.starts = [];
    window.plans = [];
    window.polls = 0;
    window.fetch = async (url, options) => {
      if (url === "/api/eco/regional-status") {
        window.polls++;
        return Response.json(window.jobs);
      }
      const body = JSON.parse(options.body);
      if (url === "/api/eco/regional-plan") {
        window.plans.push(body);
        return Response.json({steps:["Check selected dates"], jobs:body.jobs,
          monthlyReserve:window.jobs.state === "running" ? 6e9 : 0,
          blocked:body.ids.includes("west") ? "Municipal boundary missing" : null});
      }
      if (url !== "/api/eco/regional-start") throw new Error("Unexpected request");
      window.starts.push(body);
      window.jobs.moisture = {job:"ndmi", ids:body.ids, first:body.first, through:body.through,
        state:"running", stage:"Moisture progress", done:1, total:8, progressUnit:"observation dates checked",
        blockProgress:{ready:1, total:3, dates:8, withMaps:6}};
      return Response.json(window.jobs);
    };
  });
  await page.addScriptTag({content:bundle.outputFiles[0].text});
  const product = page.getByRole("combobox", {name:"Regional product"});
  const sourceNotice = page.getByText(/Original moisture archive · 8 dates from 2019-08-03 to 2021-08-30/);
  const progress = page.getByRole("progressbar", {name:"Regional progress"});
  // Check each option itself. The control remains enabled for switching
  // between the two available progress views.
  const disabledOption = value => product.locator('option[value="' + value + '"]').evaluate(el => el.matches(":disabled"));
  const area = page.getByLabel("Preparation municipalities");
  const from = page.getByLabel("From", {exact:true});
  const through = page.getByLabel("Through", {exact:true});
  const button = name => page.getByRole("button", {name, exact:true});
  const confirm = button("Confirm and prepare");
  const polls = async () => {
    const before = await page.evaluate(() => window.polls);
    await page.waitForFunction(n => window.polls >= n+2, before);
  };
  await page.evaluate(() => window.mount("ndmi"));
  await page.getByText("Municipal boundary missing").waitFor();
  assert.ok(await confirm.isDisabled());
  assert.equal(await product.inputValue(), "ndmi");
  assert.match(await product.locator("option:checked").textContent(), /Sentinel-2.*NDMI.*20 m/);
  await sourceNotice.waitFor();
  assert.equal(await from.inputValue(), "2020-02-01");
  assert.equal(await through.inputValue(), "2020-02-29");
  assert.ok(await disabledOption("hls"));
  await page.getByText(/Also reserved for the running monthly NDVI import · 6 GB/).waitFor();
  await area.selectOption("east");
  await from.fill("2020-02-12");
  await through.fill("2020-02-21");
  await confirm.waitFor();
  await button("View monthly NDVI").click();
  assert.equal(await product.inputValue(), "monthly");
  await sourceNotice.waitFor({state:"detached"});
  assert.equal(await progress.getAttribute("value"), "4");
  assert.equal(await progress.getAttribute("max"), "11");
  assert.equal(await area.inputValue(), "active");
  assert.ok(await area.isDisabled());
  await button("Review moisture import").click();
  await polls();
  await sourceNotice.waitFor();
  assert.equal(await area.inputValue(), "east");
  assert.equal(await from.inputValue(), "2020-02-12");
  assert.equal(await through.inputValue(), "2020-02-21");
  assert.deepEqual(await page.evaluate(() => window.starts), []);
  await confirm.click();
  await page.getByText("Moisture progress", {exact:true}).waitFor();
  await page.getByText(/NDMI.*20 m · 2020-02-12 – 2020-02-21/).waitFor();
  assert.equal(await progress.getAttribute("value"), "1");
  assert.equal(await progress.getAttribute("max"), "8");
  const blocks = page.getByRole("progressbar", {name:"Mainland blocks checked"});
  assert.equal(await blocks.getAttribute("max"), "3");
  assert.equal(await blocks.getAttribute("value"), "1");
  await page.getByText(/1 of 8 observation dates checked in this block/).waitFor();
  await page.getByText(/6 of 8 checks have maps/).waitFor();
  assert.ok(await from.isDisabled());
  assert.deepEqual(await page.evaluate(() => window.starts), [{jobs:["ndmi"], ids:["east"],
    first:"2020-02-12", through:"2020-02-21", confirmed:["ndmi"]}]);
  await button("View monthly NDVI").click();
  await polls();
  assert.equal(await product.inputValue(), "monthly");
  assert.equal(await progress.getAttribute("value"), "4", "Monthly progress remains independent of moisture");
  await page.getByText(/Vegetation moisture · Moisture progress · 1\/3 blocks/).waitFor();
  await button("View moisture").click();
  await polls();
  assert.equal(await product.inputValue(), "ndmi");
  await product.selectOption("monthly");
  await page.evaluate(() => Object.assign(window.jobs, {state:"complete", stage:"Monthly done"}));
  await page.getByText("Monthly done", {exact:true}).waitFor();
  assert.equal(await confirm.count(), 0);
  assert.ok(await disabledOption("rain"));
  assert.ok(await disabledOption("monthly"));
  await button("View moisture").click();
  await page.evaluate(() => Object.assign(window.jobs.moisture, {state:"paused", stage:"Moisture paused"}));
  await button("Confirm and resume").waitFor();
  assert.ok(!await disabledOption("rain"));
  assert.ok(await page.evaluate(() => window.plans.every(plan => plan.jobs[0] === "ndmi")));
  assert.equal(await page.evaluate(() => window.starts.length), 1);

  // The earlier single-worker API cannot accept an independent import.
  await page.evaluate(() => {
    window.jobs = {job:"monthly", state:"running", stage:"Old monthly worker", ids:["west"]};
    window.mount("monthly");
  });
  await page.getByText("Old monthly worker").waitFor();
  assert.ok(await product.isDisabled());
  assert.equal(await button("Review moisture import").count(), 0);
  assert.deepEqual(errors, []);
  console.log("The moisture form, monthly progress and one-worker fallback passed offline.");
} finally {
  await browser.close();
}
