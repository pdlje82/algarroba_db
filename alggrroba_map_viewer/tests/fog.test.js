import test from "node:test";
import assert from "node:assert/strict";
import { initialFog, fogFrames, withFog, quantities } from "../src/fog.js";

const frames = (changes, type = "all") => fogFrames({...initialFog,...changes}, "0123456789ab", type);

test("fog cycles keep overlapping months and hours distinct in tile and comparison keys", () => {
  const months = frames({});
  assert.equal(months.length,12);
  assert.equal(months[0].label,"January");
  assert.match(months[11].asset,/-800-24-/);
  const seasons = frames({annual:"season"});
  assert.equal(seasons.length,4);
  assert.match(seasons[0].asset,/-803-24-/);
  const hours = frames({perspective:"daily",month:7});
  assert.equal(new Set(hours.map(f=>f.asset)).size,24);
  assert.match(hours[23].asset,/-40-23-/);
  assert.equal(hours[23].label,"23:00 UTC · July");
  assert.equal(frames({annual:"custom",first:"2022-05-01",last:"2023-08-20"})[0].periodEnd, "2023-08-20");
});

test("historical dates include leap day and avoid unsupported initial cooling estimates", () => {
  const history = {perspective:"history"};
  assert.equal(frames(history).length,60);
  assert.equal(frames({...history,history:"year"}).length,5);
  const days = frames({...history,history:"day"});
  assert.equal(days.length,1826);
  assert.ok(days.some(f => f.captured === "2024-02-29"));
  assert.equal(days.at(-1).periodEnd,"2025-12-31");
  const hourly = {...history,history:"hour",day:"2021-01-01"};
  assert.equal(frames(hourly).length,23);
  assert.equal(frames(hourly, "radiation").length,24);
  assert.equal(frames({...hourly,quantity:"dominant"}, "radiation").length,23);
  assert.equal(frames({...hourly,quantity:"speed"}).length,24);
});

test("four potential maps share a single source and continue to explain preparation when unavailable", () => {
  assert.deepEqual(withFog([],null,initialFog),[]);
  assert.equal(withFog([],{ready:false},initialFog).filter(l=>!l.frames.length).length,4);
  for (const quantity of Object.keys(quantities)) {
    const layers = withFog([],{ready:true,revision:"0123456789ab"},{...initialFog,quantity});
    assert.equal(layers.length,4);
    for(const l of layers) {
      assert.equal(l.frames.length,["cold","immersion"].includes(quantity) ? 1 : 12);
      assert.match(l.frames[0].asset,/^[a-z0-9-]{1,96}$/);
    }
  }
  assert.notEqual(frames({quantity:"immersion"})[0].asset,frames({quantity:"immersion",base:1200})[0].asset);
});
