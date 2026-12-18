import assert from "node:assert/strict";
import test from "node:test";
import { fields } from "../src/field-library.js";
import { guideFor } from "../src/layer-descriptions.js";
import { fogTypes } from "../src/fog.js";
import { products, reading, surface } from "../src/lidar.js";
import { fogModes } from "../src/result-layers.js";
import { localReading } from "../src/result-guides.js";
import { mapReading } from "../src/map-readings.js";

test("every local result has a named summary and a usable reading guide before and after a run",()=>{
  for (const [kind,list] of [["terrain",Object.keys(products)],["fog",fogModes]]) {
    for (const mode of list) {
      for (const run of [undefined,{range:[800,900],hours:48}]) {
        const guide=localReading({kind,mode,run});
        assert.equal(guide.title,(kind==="terrain"?products:fogTypes)[mode][0]);
        assert.ok(guide.outline && guide.sections.length>=2);
        for (const [key,text] of guide.sections) {
          assert.ok(key && text?.length>25,mode);
          assert.doesNotMatch(text,/undefined|NaN/);
        }
      }
    }
  }
});

test("signed colours follow the actual terrain limits and fog distinguishes one hour from a frequency",()=>{
  const help=(kind,mode,options)=>localReading({kind,mode,...options}).sections.flat().join(" ");
  assert.match(help("terrain","relief"),/Blue lies below.*brown above/);
  assert.match(help("terrain","curvature"),/Brown marks crests.*teal marks hollows/);
  const relief=localReading({kind:"terrain",mode:"relief",setting:{style:"custom",custom:[-1,2]}});
  assert.match(relief.sections[0][1],/away from zero/);
  assert.deepEqual(relief.legend[1],{text:"Cream · 0.5 m",color:products.relief[4][4]});
  const bend=localReading({kind:"terrain",mode:"curvature",setting:{style:"local"},observed:[-.1,.5]});
  assert.equal(bend.legend[1].text,"Cream · 0.2 /m");
  assert.match(help("fog","all",{run:{hours:1}}),/single hour/);
  assert.match(help("fog","all",{run:{hours:48}}),/100 usable hours/);
});

test("flow cells use exactly the nine colours in the compass and skip missing directions",()=>{
  const flow=Uint8Array.from([0,1,2,3,4,5,6,7,8,255]);
  const data=new Uint8ClampedArray(flow.length*4);
  const canvas={getContext:()=>({createImageData:()=>({data}),putImageData:()=>{}})};
  surface({width:flow.length,height:1},{flow,flags:new Uint8Array(flow.length).fill(1)},"flow",0,false,null,undefined,canvas);
  const colors=products.flow[4];
  assert.equal(new Set(colors).size,9);
  colors.forEach((color,code)=>{
    assert.ok(reading("flow",code));
    assert.deepEqual([...data.slice(code*4,code*4+4)],[...Buffer.from(color.slice(1),"hex"),255]);
  });
  assert.equal(data.at(-1),0);
});

test("the catalogue and individual regional studies have interpretation and comparison text",()=>{
  const ids=fields.flatMap(f=>f[3].flatMap(g=>g[2]));
  for (const id of [...ids,...["canopy","height","support","score"].map(key=>"eco-regional-tree-0123456789abcdef-"+key)]) {
    // These have their own specialised inspectors.
    if (/^(cerra|fog|gador|result)-/.test(id)) continue;
    const item={id},guide=guideFor(item);
    const {sections}=mapReading(item,guide);
    assert.ok(guide.use && sections.every(([,text])=>text?.length>10),id);
    assert.doesNotMatch(sections.flat().join(" "),/undefined|no description|NaN/,id);
  }
});

test("changing monthly views changes the explanation and colour key together",()=>{
  const item={id:"ndvi-monthly-fused",legend:[{text:"index"}],
    ndviSeries:{views:{difference:{legend:[{text:"difference"}]},evidence:{legend:[{text:"observed"}]}}}};
  const read=view=>mapReading(item,guideFor(item),view);
  assert.deepEqual(read("observed").legend,item.legend);
  assert.match(read("observed").sections[0][1],/directly observed/);
  assert.equal(read("difference").legend[0].text,"difference");
  assert.match(read("difference").sections[0][1],/same calendar month/);
  assert.equal(read("evidence").legend[0].text,"observed");
  assert.match(read("evidence").sections[0][1],/linear estimates/);
});
