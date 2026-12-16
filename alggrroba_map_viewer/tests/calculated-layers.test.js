import test from "node:test";
import assert from "node:assert/strict";
import { calculationFor, evaluate, paletteTable, previewRaster, previewYears, treeCoverage,
  readModel, scaled, treeEvidence as model, historicalTreeEvidence as historical, validModel } from "../src/calculated-layers.js";
import { jobs, jobForLayer } from "../src/eco.js";
import { fieldCatalogue } from "../src/field-library.js";
import { guideFor } from "../src/layer-descriptions.js";
import { layerStatus } from "../src/layer-status.js";

const draft = readModel(model);
test("tree coverage distinguishes the local laser survey from published mainland frames", () => {
  const local = {year:2014, captured:"2014-12-31"};
  const wide = {year:2020, captured:"2020-12-31", regionalTree:true, coverage:99.1,
    treeCoverage:{canopy:99.1,height:76.4}};
  const layers = [{id:model.id, frames:[local,wide]}, {id:"eco-height", frames:[{...local, coverage:7.03}]}];
  const pilot = treeCoverage({layers}, model.id, 2014);
  assert.match(pilot.detail, /7.03% of the original Andarax/);
  assert.deepEqual(pilot.links.map(l => l.date), ["2020-12-31"]);
  layers.push({id:historical.id, frames:[{...wide,...local}]});
  assert.deepEqual(treeCoverage({layers}, "eco-support", 2014).links.map(l => l.id), [model.id, historical.id]);
  const region = treeCoverage({layers}, model.id, 2020);
  assert.match(region.label, /99.1% of mainland/);
  assert.match(region.detail, /Height 76.4%/);
  assert.deepEqual(region.links, []);
  assert.equal(treeCoverage({layers}, historical.id, 2014).links[0].id, model.id);
  assert.equal(treeCoverage({layers}, "eco-summer", 2014), null);
});

test("the 2014 mainland score tracks usable laser returns separately from downloaded survey coverage", () => {
  const height = {year:2014, captured:"2014-12-01", coverage:57.21, regionalTree:true};
  const layers = [{id:"eco-height", frames:[height]}, {id:model.id, frames:[]}];
  assert.match(treeCoverage({layers}, model.id, 2014).label, /No 10 m score saved/);
  layers[1].frames.push({...height, captured:"2014-12-31", coverage:52, treeCoverage:{height:57.21}});
  const score = treeCoverage({layers}, "eco-support", 2014);
  assert.match(score.label, /52% of mainland scored/);
  assert.match(score.detail, /57.21% of mainland/);
  assert.match(score.detail, /zero heights stay blank/);
  assert.ok(!score.pilot);
  assert.deepEqual(score.links, []);
  assert.equal(jobs.height2014, undefined, "Map preparation never opts into the survey download");
});

const cells = {
  canopy:[37.7189826965332, 0, null], height:[10.928999900817871, null, null],
  summer:[.4418894052505493, null, .35], amplitude:[.23552662134170532, null, .12],
  stability:[.008329582400619984, null, .05],
};
const round = value => Math.round(value * 10) / 10;
const grid = {width:3, height:1, inputs:cells};

test("tree score and its quality open the same editor without changing unrelated layers", () => {
  assert.equal(calculationFor("eco-score"), model);
  assert.equal(calculationFor("eco-support"), model);
  assert.equal(calculationFor("eco-canopy"), undefined);
  assert.equal(calculationFor("eco-regional-tree-1122334455667788-score"), undefined);
  assert.deepEqual(previewYears(model, {layers:[
    {id:"eco-score",frames:[{year:2020}]}, {id:"eco-height",frames:[{year:2014},{year:2020}]},
    {id:"eco-canopy",frames:[{captured:"2019-07-01"}]}, {id:"eco-summer",frames:[{year:2024}]},
  ]}),[2014,2019,2020]);
});

test("the 10 m editor distinguishes saved surveys from published scores and historical-only years", () => {
  const manifest = {eco:{treeYears:[2024,2022,2022], history:{years:[2023]}}, layers:[
    {id:model.id, frames:[{year:2021}]},
    {id:"eco-height", frames:[{year:2014},{year:2020}]},
    {id:"eco-canopy", frames:[{year:2017},{year:2021}]},
    {id:"eco-summer", frames:[{year:2026}]},
  ]};
  assert.deepEqual(previewYears(model, manifest), [2014,2017,2020,2021,2022,2024]);
  assert.deepEqual(previewYears(historical, manifest), [2023]);
  assert.equal(treeCoverage(manifest, model.id, 2026), null);
  const preview = treeCoverage(manifest, model.id, 2024);
  assert.ok(preview.previewOnly);
  assert.match(preview.label, /No saved 10 m score/);
  manifest.layers[0].frames.push({year:2024, regionalTree:true, coverage:80,
    treeCoverage:{canopy:80}, canopySource:"Copernicus Tree Cover Density"});
  const published = treeCoverage(manifest, "eco-support", 2024);
  assert.ok(!published.previewOnly);
  assert.match(published.detail, /Tree cover 80%.*Copernicus Tree Cover Density/);
});

test("the browser reproduces raw 2020 probe inputs, contributions and support", () => {
  const {score,quality,rows} = evaluate(model,draft,cells);
  assert.equal(round(score),63.3);
  assert.equal(round(quality),72.6);
  assert.deepEqual(rows.map(row=>round(row.points)),[17,30,6.5,5.3,4.6]);
  assert.ok(Math.abs(rows.reduce((n,r)=>n+r.points,0)-score)<1e-8);
  const noHeight = readModel(model,{weights:{...draft.weights,height:0}});
  const revised = evaluate(model,noHeight,cells);
  assert.equal(round(revised.score),47.6);
  assert.equal(round(revised.quality),84.2);
  assert.equal(revised.rows[1].points,null);
  assert.equal(draft.weights.height,30);
});

test("the historical editor has independent sources, settings and preparation", () => {
  const manifest = {
    eco: { weights:{...model.defaults, canopy:5}, requireAll:true, treeRegional:true,
      history:{weights:{...historical.defaults, canopy:65}, requireAll:false, years:[2011,2008,2011,2023]} },
    layers:[{id:"eco-height",frames:[{year:2014}]}, {id:"eco-history-score",frames:[{year:2023}]}],
  };
  for (const id of ["eco-history-score","eco-history-support"]) {
    assert.ok(fieldCatalogue([{id}]).find(f => f.id === "veg").groups.some(g => g.id === "trees"));
    assert.equal(calculationFor(id), historical);
    assert.equal(jobForLayer(id), "history");
    const guide = guideFor({id});
    assert.match(guide.source, /CSIC/);
    assert.match(guide.preprocessing, /shrubs/i);
    assert.match(guide.compare, /30 m|reference period/);
  }
  assert.equal(layerStatus({id:historical.id},manifest).badge.label, "Build pending");
  assert.equal(jobs.history, undefined, "General preparation must leave the historical model alone");
  assert.equal(historical.endpoint, "history-preview");
  assert.notEqual(historical.storage, model.storage);
  assert.equal(historical.supported(manifest), true);
  assert.equal(historical.supported({eco:{treeRegional:true}}), false);
  assert.deepEqual(historical.published(manifest), {weights:manifest.eco.history.weights, requireAll:false});
  assert.deepEqual(model.published(manifest), {weights:manifest.eco.weights, requireAll:true});
  assert.deepEqual(previewYears(historical,manifest), [2008,2011,2023]);
  assert.deepEqual(previewYears(model,manifest), [2014]);
});

test("historical median vegetation height is limited evidence and missing values stay blank", () => {
  const config = readModel(historical);
  const inputs = {height:[3.5, null, 0], canopy:[null, null, null]};
  const proxy = evaluate(historical, config, inputs);
  assert.equal(proxy.score, 50);
  assert.equal(proxy.quality, 30);
  assert.equal(evaluate(historical, {...config, requireAll:true}, inputs).score, null);
  assert.equal(evaluate(historical, config, inputs, 1).score, null);
  assert.equal(evaluate(historical, config, inputs, 2).score, 0);
  assert.equal(evaluate(historical, config, {summer:[0.6]}).score, null);
});

test("zero is a measurement, missing inputs are rescaled, and structural gaps stay blank", () => {
  const result = evaluate(model,draft,cells,1);
  assert.equal(result.score,0);
  assert.equal(result.quality,45);
  assert.equal(result.rows[0].effective,100);
  assert.equal(result.rows[0].points,0);
  assert.equal(evaluate(model,draft,cells,2).score,null);
  const strict = {...draft, requireAll:true};
  assert.equal(evaluate(model,strict,cells,1).score,null);
  assert.equal(validModel(model,readModel(model,{weights:{canopy:0,height:0}})),false);
  assert.equal(validModel(model,readModel(model,{weights:{canopy:0,height:1}})),true);
  assert.equal(readModel(model,{weights:{height:-10}}).weights.height,30);
  assert.equal(readModel(model,{weights:{canopy:45}}).requireAll,false);
  for (const config of [draft,strict]) for (const quality of [true,false]) {
    const values=previewRaster(model,config,grid,quality);
    for(let i=0;i<values.length;i++) {
      const expected=evaluate(model,config,cells,i)[quality ? "quality" : "score"];
      if(expected === null) assert.ok(Number.isNaN(values[i]));
      else assert.ok(Math.abs(expected-values[i])<1e-4);
    }
  }
});

test("independent layer definitions can use descending scales and uneven colour stops", () => {
  const layer = {id:"fixture",defaults:{a:3,b:1},inputs:[{key:"a",scale:[10,0]},{key:"b",scale:[12,20]}]};
  const config=readModel(layer);
  assert.ok(validModel(layer,config));
  assert.equal(scaled(layer.inputs[0],null),null);
  assert.equal(scaled(layer.inputs[0],-2),1);
  assert.equal(scaled(layer.inputs[1],200),1);
  assert.equal(evaluate(layer,config,{a:[5],b:[20]}).score,62.5);
  assert.equal(evaluate(layer,config,{b:[16]}).score,50);
  const colors=paletteTable([[0,"#000000"],[25,"#00ff00"],[100,"#ffffff"]]);
  assert.deepEqual(colors[25],[0,255,0]);
  assert.deepEqual(colors[100],[255,255,255]);
});
