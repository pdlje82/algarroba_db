import assert from 'node:assert/strict';
import {writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
const out=process.env.KGB_RESIZE_OUTPUT || fileURLToPath(new URL('../research/sidebar-performance-20261116/',import.meta.url)),base='http://127.0.0.1:8790';
const health=await(await fetch(base+'/api/health')).json();
assert.notEqual(health.project.replaceAll('\\','/'),'C:/Users/JanEngelke/git_private/algarroba_db');
const {chromium}=await import(pathToFileURL('C:/Users/JanEngelke/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs').href);
const THREE=await import(pathToFileURL('C:/Users/JanEngelke/git_private/algarroba_db/node_modules/three/build/three.module.js').href);
const {buildScene,sceneRectangles}=await import(pathToFileURL('C:/Users/JanEngelke/git_private/algarroba_db/frontend/scene.ts').href);
const browser=await chromium.launch({channel:'msedge',headless:true}),page=await browser.newPage({viewport:{width:1600,height:1100},reducedMotion:'reduce'});
page.setDefaultTimeout(18000);
const checks=[],errors=[],forbidden=[];
page.on('pageerror',e=>errors.push(e.message));
await page.route('**/api/**',route=>{if(!['GET','HEAD','OPTIONS'].includes(route.request().method())){forbidden.push(route.request().url());return route.abort('blockedbyclient');}return route.continue();});
const check=(label,value=true)=>{assert.ok(value,label);checks.push(label);console.log('PASS',label);};
const idle=async()=>{await page.locator('.graph-canvas canvas').waitFor();await page.locator('.loading').waitFor({state:'hidden'});await page.waitForTimeout(500);};
const width=async selector=>(await page.locator(selector).boundingBox()).width;
const pref=key=>page.evaluate(key=>localStorage.getItem(key),key);
const down=async handle=>{const b=await handle.boundingBox(),x=b.x+b.width/2,y=b.y+220;await handle.evaluate(el=>el.addEventListener('pointerdown',e=>el.dataset.qaPointer=String(e.pointerId),{once:true}));await page.mouse.move(x,y);await page.mouse.down();return{x,y};};
const state=()=>page.evaluate(()=>{const h=JSON.parse(localStorage.getItem('kgb:exploration:v6')).history;return h.entries[h.index];});
let failure;
try{
  await page.goto(base);await idle();
  await page.getByRole('combobox',{name:'Centre',exact:true}).selectOption('holm-oak');await idle();
  await page.getByRole('combobox',{name:'Centre',exact:true}).selectOption('carob-community-almeria');await idle();
  for(const [panel,label,selector,key,direction] of [
    ['navigation','Resize knowledge navigation','.sidebar','kgb:navigation:width:v1',1],
    ['inspector','Resize topic inspector','.inspector','kgb:inspector:width:v1',-1],
  ]){
    const handle=page.getByRole('separator',{name:label,exact:true});await handle.dblclick();await idle();
    const before=await width(selector),stored=await pref(key);
    let p=await down(handle);await page.mouse.move(p.x+80*direction,p.y);await page.waitForTimeout(100);
    check(`${panel}: drag shows immediate preview`,Math.abs(await width(selector)-before-80)<2);
    check(`${panel}: preview leaves saved preference unchanged`,await pref(key)===stored);
    await page.keyboard.press('Escape');await page.mouse.up();await idle();
    check(`${panel}: Escape restores width and stored preference`,Math.abs(await width(selector)-before)<2&&await pref(key)===stored);
    check(`${panel}: Escape clears drag marker`,await page.locator('[data-sidebar-resizing]').count()===0);
    p=await down(handle);await page.mouse.move(p.x+60*direction,p.y);await page.waitForTimeout(60);
    await handle.evaluate(el=>el.dispatchEvent(new PointerEvent('pointercancel',{pointerId:Number(el.dataset.qaPointer),pointerType:'mouse',bubbles:true})));
    await page.mouse.up();await idle();
    check(`${panel}: pointer cancellation restores width without saving`,Math.abs(await width(selector)-before)<2&&await pref(key)===stored);
    p=await down(handle);
    await handle.evaluate((el,{x,y,direction})=>{
      const pointerId=Number(el.dataset.qaPointer);
      el.dispatchEvent(new PointerEvent('pointermove',{pointerId,pointerType:'mouse',bubbles:true,clientX:x+25*direction,clientY:y,buttons:1,isPrimary:true}));
      // Both events arrive in one JavaScript task before the queued animation frame;
      // the up event deliberately supplies a newer final coordinate.
      el.dispatchEvent(new PointerEvent('pointerup',{pointerId,pointerType:'mouse',bubbles:true,clientX:x+95*direction,clientY:y,buttons:0,isPrimary:true}));
    },{...p,direction});
    await page.mouse.up();await idle();
    check(`${panel}: release commits the newest sample before queued paint`,Math.abs(await width(selector)-before-95)<2&&Number(await pref(key))===before+95);
    check(`${panel}: layer controls return after release`,await page.locator('.layer-close-button:visible').count()>0);
    // A stored wider preference must survive a click without movement while clamped.
    await handle.focus();await page.keyboard.press('End');await idle();
    const widerPreference=await pref(key);
    await page.setViewportSize({width:1200,height:1100});await idle();
    check(`${panel}: narrow viewport clamps the wider stored preference`,await width(selector)<Number(widerPreference));
    await down(handle);await page.mouse.up();await idle();
    check(`${panel}: no-movement release preserves the wider preference`,await pref(key)===widerPreference);
    await page.setViewportSize({width:1600,height:1100});await idle();
    check(`${panel}: widening viewport restores preference after no-movement click`,Math.abs(await width(selector)-Number(widerPreference))<2);
    await handle.dblclick();await idle();
  }
  const catalog=await(await fetch(base+'/api/catalog')).json();
  const point=async()=>{
    const s=await state(),rect=await page.locator('.graph-canvas').boundingBox(),scene=buildScene(s,s.view,catalog,rect.width/rect.height),card=scene.cards.find(c=>c.id===s.centre);
    const camera=new THREE.PerspectiveCamera(50,rect.width/rect.height,.1,250000);
    camera.position.copy(s.camera.position);camera.lookAt(new THREE.Vector3().copy(s.camera.target));camera.updateMatrixWorld();
    const p=new THREE.Vector3(card.position.x+scene.offset.x,-card.position.y+scene.offset.y,6).project(camera);
    return{x:rect.x+(p.x+1)*rect.width/2,y:rect.y+(1-p.y)*rect.height/2,label:card.record.label};
  };
  let p=await point();await page.mouse.move(p.x,p.y);await page.waitForTimeout(150);
  check('After resizing, dense graph cards still show pointer hover',await page.locator('.graph-canvas').evaluate(el=>el.style.cursor)==='pointer');
  await page.mouse.click(p.x,p.y);await idle();
  check('After resizing, graph picking selects the correct topic',await page.locator('.inspector-header h2').innerText()===p.label);
  await page.getByRole('combobox',{name:'Appearance',exact:true}).selectOption('dark');await idle();
  check('Theme changes still apply after resource reuse',await page.locator('html').getAttribute('data-theme')==='dark');
  check('Selected topic remains correct after dark theme rebuild',await page.locator('.inspector-header h2').innerText()===p.label);
  p=await point();await page.mouse.move(p.x+5,p.y+5);await page.mouse.move(p.x,p.y);await page.waitForTimeout(150);
  check('Dark theme retains graph hover after resize',await page.locator('.graph-canvas').evaluate(el=>el.style.cursor)==='pointer');
  await page.screenshot({path:join(out,'optimized-dense-selected-dark.png')});
  await page.getByRole('combobox',{name:'Appearance',exact:true}).selectOption('light');await idle();
  check('Light theme can be restored with all layers present',await page.locator('html').getAttribute('data-theme')==='light'&&await page.locator('.layer-close-button').count()===3);
  await page.getByRole('button',{name:'Fit',exact:true}).click();await idle();
  {
    const s=await state(),rect=await page.locator('.graph-canvas').boundingBox(),scene=buildScene(s,s.view,catalog,rect.width/rect.height);
    const camera=new THREE.PerspectiveCamera(50,rect.width/rect.height,.1,250000);camera.position.copy(s.camera.position);camera.lookAt(new THREE.Vector3().copy(s.camera.target));camera.updateMatrixWorld();
    const corners=sceneRectangles(scene).flatMap(r=>[-1,1].flatMap(dx=>[-1,1].map(dy=>new THREE.Vector3(r.position.x+scene.offset.x+dx*r.width/2,-r.position.y+scene.offset.y+dy*r.height/2,6).project(camera))));
    check('Every dense card and connection-label corner fits in the actual resized canvas',corners.every(p=>p.x>=-1&&p.x<=1&&p.y>=-1&&p.y<=1&&p.z>=-1&&p.z<=1));
  }
  const beforeClose=await page.locator('.layer-close-button').count();await page.locator('.layer-close-button:visible').last().click();await idle();
  check('Layer-close controls still remove the picked layer after resizing and theme changes',await page.locator('.layer-close-button').count()===beforeClose-1);
  await page.evaluate(()=>localStorage.setItem('kgb:navigation:width:v1','invalid-width'));await page.reload();await idle();
  check('Invalid saved width displays an explicit restoration status',await page.getByRole('status').filter({hasText:'Panel widths could not be restored'}).isVisible());
  await page.getByRole('separator',{name:'Resize knowledge navigation',exact:true}).dblclick();await idle();
  check('Explicit width reset recovers from an invalid stored preference',await page.getByRole('status').filter({hasText:'Panel widths could not be restored'}).count()===0&&await pref('kgb:navigation:width:v1')==='260');
  await page.evaluate(()=>{const set=Storage.prototype.setItem;window.qaRestoreStorage=()=>Storage.prototype.setItem=set;Storage.prototype.setItem=function(key,value){if(key==='kgb:navigation:width:v1')throw new DOMException('QA write denied','QuotaExceededError');return set.call(this,key,value);};});
  const nav=page.getByRole('separator',{name:'Resize knowledge navigation',exact:true});await nav.focus();await page.keyboard.press('ArrowRight');await idle();
  check('Storage write failure keeps active width and displays a save error',Math.abs(await width('.sidebar')-280)<2&&await page.getByRole('status').filter({hasText:'Panel width could not be saved'}).isVisible());
  await page.evaluate(()=>window.qaRestoreStorage());await nav.dblclick();await idle();
  check('Retrying a width change recovers from storage write failure',await pref('kgb:navigation:width:v1')==='260'&&await page.getByRole('status').filter({hasText:'Panel width could not be saved'}).count()===0);
  check('No browser errors',errors.length===0);check('No backend mutations',forbidden.length===0);
}catch(error){failure={message:error.message,stack:error.stack};console.error(error);try{await page.screenshot({path:join(out,'dense-interactions-failure.png')});}catch{}}
finally{writeFileSync(join(out,'dense-resize-interactions.json'),JSON.stringify({status:failure?'failed':'passed',health,checks,errors,forbidden,failure},null,2)+'\n');await Promise.race([browser.close(),new Promise(resolve=>setTimeout(resolve,2000))]);}
process.exit(failure?1:0);
