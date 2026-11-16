import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

const out = process.env.KGB_RESIZE_OUTPUT || fileURLToPath(new URL('../research/sidebar-performance-20261116/', import.meta.url));
const optimized = process.argv.includes('--optimized');
const mode = optimized ? 'optimized' : 'baseline';
const base = 'http://127.0.0.1:8790';
const health = await (await fetch(base + '/api/health')).json();
assert.equal(health.application, 'algarroba-knowledge-browser');
assert.notEqual(health.project.replaceAll('\\', '/').replace(/\/$/, ''), 'C:/Users/JanEngelke/git_private/algarroba_db');
const {chromium} = await import(pathToFileURL('C:/Users/JanEngelke/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs').href);
const {buildScene, sceneRectangles} = await import(pathToFileURL('C:/Users/JanEngelke/git_private/algarroba_db/frontend/scene.ts').href);
const {boxesOverlap} = await import(pathToFileURL('C:/Users/JanEngelke/git_private/algarroba_db/frontend/relationshipCircle.ts').href);
const browser = await chromium.launch({channel:'msedge', headless:true});
const page = await browser.newPage({viewport:{width:1600,height:1100},reducedMotion:'reduce'});
page.setDefaultTimeout(30000);
const errors=[],forbidden=[],checks=[],measurements=[];
page.on('pageerror',e=>errors.push(e.message));
await page.route('**/api/**',route=>{
  if(!['GET','HEAD','OPTIONS'].includes(route.request().method())){forbidden.push(route.request().method()+' '+route.request().url());return route.abort('blockedbyclient');}
  return route.continue();
});
await page.addInitScript(()=>{
  const create=document.createElement.bind(document),set=Storage.prototype.setItem;
  window.resizeMeasure={active:false,canvasCreations:0,cardCanvases:0,writes:[],gaps:[],last:0};
  document.createElement=function(name,...args){const element=create(name,...args);if(name.toLowerCase()==='canvas'&&window.resizeMeasure.active)window.resizeMeasure.canvasCreations++;return element;};
  const counted=new WeakSet();
  for(const field of ['width','height']){
    const descriptor=Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype,field);
    Object.defineProperty(HTMLCanvasElement.prototype,field,{...descriptor,set(value){descriptor.set.call(this,value);if(window.resizeMeasure.active&&this.width===702&&this.height===372&&!counted.has(this)){counted.add(this);window.resizeMeasure.cardCanvases++;}}});
  }
  Storage.prototype.setItem=function(key,value){if(window.resizeMeasure.active)window.resizeMeasure.writes.push({key,time:performance.now()});return set.call(this,key,value);};
  const frame=now=>{const m=window.resizeMeasure;if(m.active){if(m.last)m.gaps.push(now-m.last);m.last=now;}requestAnimationFrame(frame);};requestAnimationFrame(frame);
});
const check=(name,value=true)=>{assert.ok(value,name);checks.push(name);console.log('PASS',name);};
const idle=async()=>{await page.locator('.graph-canvas canvas').waitFor();await page.locator('.loading').waitFor({state:'hidden'});await page.waitForTimeout(1400);};
const current=()=>page.evaluate(async()=>{
  const local=JSON.parse(localStorage.getItem('kgb:exploration:v6')||'null');
  const mirror=await new Promise(resolve=>{const request=indexedDB.open('kgb-exploration',1);request.onerror=()=>resolve(null);request.onsuccess=()=>{const db=request.result,q=db.transaction('sessions').objectStore('sessions').get('kgb:exploration:v6');q.onsuccess=()=>{resolve(q.result);db.close();};q.onerror=()=>resolve(null);};});
  const newest=[local,mirror].filter(Boolean).sort((a,b)=>b.savedAt-a.savedAt)[0];
  if(!newest)throw Error('No captured browser session');
  const h=newest.history;return {state:h.entries[h.index],index:h.index,length:h.entries.length};
});
const direction=s=>{const c=s.camera,v=['x','y','z'].map(k=>c.position[k]-c.target[k]),l=Math.hypot(...v);return v.map(n=>n/l);};
const metrics=async cdp=>Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics.map(m=>[m.name,m.value]));
const sample=()=>page.evaluate(()=>{const m=window.resizeMeasure,g=m.gaps.slice().sort((a,b)=>a-b),quantile=p=>g.length?g[Math.floor((g.length-1)*p)]:null;return {canvasCreations:m.canvasCreations,cardCanvases:m.cardCanvases,storageWrites:m.writes.slice(),frameSamples:g.length,frameP50:quantile(.5),frameP95:quantile(.95),frameMax:g.at(-1)||null,longFrames:g.filter(n=>n>50).length};});
const reset=()=>page.evaluate(()=>{Object.assign(window.resizeMeasure,{active:true,canvasCreations:0,cardCanvases:0,writes:[],gaps:[],last:0});});
const validateScene=async(catalog,label)=>{
  const {state}=await current(),bounds=await page.locator('.canvas-wrap').boundingBox(),scene=buildScene(state,state.view,catalog,bounds.width/bounds.height);
  const boxes=sceneRectangles(scene).map(r=>({...r.position,width:r.width,height:r.height}));
  for(let i=0;i<boxes.length;i++)for(let j=i+1;j<boxes.length;j++)assert.ok(!boxesOverlap(boxes[i],boxes[j],0),`${label}: cards and labels do not overlap`);
  return {state,scene};
};
let failure;
try{
  await page.goto(base);await idle();
  const catalog=await(await fetch(base+'/api/catalog')).json();
  await page.getByRole('combobox',{name:'Centre',exact:true}).selectOption('holm-oak');await idle();
  await page.getByRole('combobox',{name:'Centre',exact:true}).selectOption('carob-community-almeria');await idle();
  await page.getByRole('button',{name:'Turn right',exact:true}).click();await page.getByRole('button',{name:'Tilt up',exact:true}).click();await idle();
  const initial=await current();
  check('Dense real carob-neighbour graph has at least 20 visible topics',Object.keys(initial.state.positions).length>=20);
  check('Dense graph retains prior layers',await page.locator('.layer-close-button').count()>=2);
  await validateScene(catalog,'initial');
  await page.screenshot({path:join(out,`${mode}-dense-before.png`)});
  const cdp=await page.context().newCDPSession(page);await cdp.send('Performance.enable');
  for(const [panel,label,delta,key,selector] of [
    ['navigation','Resize knowledge navigation',150,'kgb:navigation:width:v1','.sidebar'],
    ['inspector','Resize topic inspector',-180,'kgb:inspector:width:v1','.inspector'],
  ]){
    const separator=page.getByRole('separator',{name:label,exact:true});
    await separator.dblclick();await idle();
    const before=await current(),startWidth=(await page.locator(selector).boundingBox()).width,box=await separator.boundingBox();
    const x=box.x+box.width/2,y=box.y+250,basePositions=structuredClone(before.state.positions),facts=before.state.view.edges.map(e=>e.id).sort(),ids=Object.keys(basePositions).sort(),originalDirection=direction(before.state);
    await reset();const cpuBefore=await metrics(cdp);const started=Date.now();
    await page.mouse.move(x,y);await page.mouse.down();
    const pointerCosts=[];
    for(let step=1;step<=36;step++){
      const t=Date.now();await page.mouse.move(x+delta*step/36,y);pointerCosts.push(Date.now()-t);await page.waitForTimeout(12);
    }
    await page.waitForTimeout(120);
    const during=await sample(),duringState=await current(),cpuDuring=await metrics(cdp);
    const liveWidth=(await page.locator(selector).boundingBox()).width;
    check(`${panel}: live divider follows the requested width`,Math.abs(liveWidth-(startWidth+Math.abs(delta)))<2);
    check(`${panel}: graph identity and factual edges survive live drag`,JSON.stringify(Object.keys(duringState.state.positions).sort())===JSON.stringify(ids)&&JSON.stringify(duringState.state.view.edges.map(e=>e.id).sort())===JSON.stringify(facts));
    if(optimized){
      check(`${panel}: no card textures are rebuilt during drag`,during.cardCanvases===0);
      check(`${panel}: preference is not written during drag`,during.storageWrites.every(w=>w.key!==key));
      check(`${panel}: drag does not publish intermediate layout into history`,JSON.stringify(duringState.state.positions)===JSON.stringify(basePositions));
      check(`${panel}: smoothness sample includes at least 30 rendered frames`,during.frameSamples>=30);
      check(`${panel}: 95 percent of drag frames stay below 50 ms`,during.frameP95<50);
    }
    await page.mouse.up();await idle();
    const after=await sample(),cpuAfter=await metrics(cdp),end=await current();
    await page.evaluate(()=>window.resizeMeasure.active=false);
    check(`${panel}: release retains history length and current entry`,before.length===end.length&&before.index===end.index);
    check(`${panel}: release retains every topic and factual edge`,JSON.stringify(Object.keys(end.state.positions).sort())===JSON.stringify(ids)&&JSON.stringify(end.state.view.edges.map(e=>e.id).sort())===JSON.stringify(facts));
    check(`${panel}: release preserves camera direction`,direction(end.state).every((n,i)=>Math.abs(n-originalDirection[i])<1e-4));
    await validateScene(catalog,panel+' released');
    if(optimized){
      check(`${panel}: width preference commits once on release`,after.storageWrites.filter(w=>w.key===key).length===1);
      check(`${panel}: unchanged card textures survive final reflow`,after.cardCanvases===0);
    }
    const cpu=m=>({taskMs:(m.TaskDuration-cpuBefore.TaskDuration)*1000,scriptMs:(m.ScriptDuration-cpuBefore.ScriptDuration)*1000,layoutMs:(m.LayoutDuration-cpuBefore.LayoutDuration)*1000,layouts:m.LayoutCount-cpuBefore.LayoutCount});
    const result={panel,visibleTopics:ids.length,factualEdges:facts.length,backgroundLayers:(await page.locator('.layer-close-button').count())-1,inputSteps:36,dragWallMs:Date.now()-started,pointerLatencyP95:pointerCosts.sort((a,b)=>a-b)[Math.floor(pointerCosts.length*.95)],during,after,cpuDuring:cpu(cpuDuring),cpuTotal:cpu(cpuAfter)};
    measurements.push(result);console.log('MEASURE',JSON.stringify({panel:result.panel,visibleTopics:result.visibleTopics,factualEdges:result.factualEdges,backgroundLayers:result.backgroundLayers,frameP95:during.frameP95,cardCanvases:during.cardCanvases,storageWrites:during.storageWrites.length,cpuDuring:result.cpuDuring}));
    await page.screenshot({path:join(out,`${mode}-dense-${panel}.png`)});
  }
  check('No browser errors',errors.length===0);check('No backend mutations',forbidden.length===0);
}catch(error){failure={message:error.message,stack:error.stack};console.error(error);try{await page.screenshot({path:join(out,`${mode}-dense-failure.png`)});}catch{}}
finally{
  mkdirSync(out,{recursive:true});writeFileSync(join(out,`${mode}-dense-resize.json`),JSON.stringify({status:failure?'failed':'passed',mode,health,checks,errors,forbidden,measurements,failure},null,2)+'\n');
  await Promise.race([browser.close(),new Promise(resolve=>setTimeout(resolve,2000))]);
}
process.exit(failure?1:0);
