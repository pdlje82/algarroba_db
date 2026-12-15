import test from "node:test";
import assert from "node:assert/strict";
import { calculationFor, evaluate, paletteTable, previewRaster, previewYears,
  readModel, scaled, treeEvidence as model, validModel } from "../src/calculated-layers.js";

const draft = readModel(model);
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
