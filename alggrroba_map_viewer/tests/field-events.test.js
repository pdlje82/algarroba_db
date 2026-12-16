import { build } from "esbuild";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { resolve } from "node:path";

// Render the actual JSX in memory, without a viewer server, map engine or browser.
const {outputFiles} = await build({
  write:false, bundle:true, format:"esm", platform:"node", loader:{".css":"empty"},
  banner:{js:"import { createRequire } from 'node:module'; const require=createRequire("+JSON.stringify(import.meta.url)+");"},
  stdin:{loader:"jsx", resolveDir:resolve(import.meta.dirname, ".."), contents:`
    import React from "react";
    import { renderToStaticMarkup } from "react-dom/server";
    import { gadorLayers, FireStudy, GadorInspector } from "./src/field-events.jsx";
    export {gadorLayers};
    export const renderFire = props => renderToStaticMarkup(<FireStudy {...props}/>);
    export const renderGador = props => renderToStaticMarkup(<GadorInspector {...props}/>);
  `},
});
const {renderFire, renderGador, gadorLayers} = await import("data:text/javascript;base64," +
  Buffer.from(outputFiles[0].contents).toString("base64"));

const records = ["plantations","projects","postfire"].flatMap(name =>
  JSON.parse(readFileSync(new URL("../data/gador-" + name + ".geojson", import.meta.url))).features);
const model = { records, settings:{plantations:true, projects:true, restoration:false, follow:true},
  day:"2020-04-04", selection:{id:"gador-north96"} };
const field = {id:"veg",number:"03",title:"Vegetation"};

test("Gádor layer identities, independent toggles and documented locations survive the field layout", () => {
  const changes = [];
  const layers = gadorLayers({...model,change:patch=>changes.push(patch)});
  assert.deepEqual(layers.map(l=>l.id), ["gador-plantations","gador-projects","gador-restoration"]);
  layers[1].toggle();
  layers[2].toggle();
  assert.deepEqual(changes,[{projects:false},{restoration:true}]);
  const html = renderGador({model, field, item:layers[1]});
  assert.match(html,/4 mapped here · 3 archive only/);
  assert.match(html,/Archive only · no mapped location/);
  assert.match(html,/No mapped location/);
  assert.doesNotMatch(html,/Show on map and zoom/);
  assert.match(html,/No verified project boundaries/);
  assert.match(renderGador({model,field,item:layers[0]}), /Reconstructed stand outline/);
});

test("mapped Gádor selections keep the record and explain the future date and estimated extent", () => {
  const item = gadorLayers(model)[2];
  const html = renderGador({model:{...model,selection:{id:"terque-2022",fromMap:true}},field,item});
  assert.match(html,/Reconstructed overlap/);
  assert.match(html,/Fire overlap · 702.5 ha/);
  assert.match(html,/Show all dates and zoom/);
  assert.match(html,/cannot be used to measure treated land/);
});

function fireStudy(id, type = "Polygon") {
  const feature = {id,geometry:{type},properties:{name:"Example",start:"2019-07-13",studyAreaHa:8,
    source:"Example inventory",sourceUrl:"https://example.org",status:"Official perimeter"}};
  return {eventId:id, day:"2021-04-30", items:new Map(), regionalPreparation:()=>{},
    fire:{available:true, features:[feature], allFeatures:[feature],analysis:{}},
    manifest:{regional:{},eco:{fires:{}}}};
}

test("fire evidence and reference-cell actions are keyed to the selected fire", () => {
  const id = "terque-2019-07-13";
  const props = fireStudy(id);
  props.fire.analysis[id]={comparison:true,areaHa:6};
  props.manifest.eco.fires[id]={pilot:true,matchedCells:12,controlCells:9,series:[{recovery:0,canopy:0}]};
  props.items.set("eco-controls",{frames:[{fireId:"other"}]});
  const html = renderFire(props);
  assert.match(html,/Before \/ after/);
  assert.match(html,/75.0% of the regional footprint/);
  assert.match(html,/disabled="">Reference cells/);
  assert.match(html,/Recovery chart/);
  assert.match(html,/Matched unburned reference cells/);
  assert.match(html,/Post-fire restoration/);
  assert.match(html,/Example inventory/);
  props.items.get("eco-controls").frames.push({fireId:id});
  assert.doesNotMatch(renderFire(props),/disabled="">Reference cells/);
  props.manifest.eco.fires[id].matchedCells = 0;
  assert.match(renderFire(props), /without matched unburned cells/);
});

test("a dated perimeter can prepare a pair, a point cannot, and neither inherits the pilot tools", () => {
  const html = renderFire(fireStudy("regional"));
  assert.match(html,/Prepare pair/);
  assert.match(html,/Prepare height and canopy/);
  assert.doesNotMatch(html,/Recovery chart/);
  const point = renderFire(fireStudy("reported","Point"));
  assert.match(point,/No mapped perimeter/);
  assert.doesNotMatch(point,/Prepare pair|Prepare height|Recovery chart/);
});
