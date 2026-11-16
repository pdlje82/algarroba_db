import { chromium } from 'file:///C:/Users/JanEngelke/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import { mkdir, writeFile } from 'node:fs/promises';
import { pathToFileURL, fileURLToPath } from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';

const edition=path.dirname(fileURLToPath(import.meta.url));
const shots=path.join(edition,'research','screenshots');
await mkdir(shots,{recursive:true});
const browser=await chromium.launch({channel:'msedge',headless:true});
const results=[];
try {
  for(const [file,width,height,scheme] of [
    ['listening.html',1200,900,'light'],['listening.html',390,844,'light'],
    ['reference-companion.html',1200,900,'light'],['reference-companion.html',390,844,'light'],
    ['listening.html',390,844,'dark']]) {
    const page=await browser.newPage({viewport:{width,height},colorScheme:scheme});
    const errors=[];page.on('pageerror',e=>errors.push(String(e)));
    await page.goto(pathToFileURL(path.join(edition,file)).href,{waitUntil:'load'});
    const checks=await page.evaluate(()=>{
      const ids=[...document.querySelectorAll('[id]')].map(e=>e.id);
      return {title:document.title,scrollWidth:document.documentElement.scrollWidth,
        chapters:document.querySelectorAll('section.chapter').length,
        tables:document.querySelectorAll('table').length,
        textLength:document.body.innerText.length,lang:document.documentElement.lang,
        duplicateIds:ids.filter((id,i)=>ids.indexOf(id)!==i),
        brokenAnchors:[...document.querySelectorAll('a[href^="#"]')].filter(e=>!document.getElementById(decodeURIComponent(e.hash.slice(1)))).map(e=>e.hash)};
    });
    assert.equal(checks.lang,'en');assert(checks.scrollWidth<=width+1);
    assert(checks.textLength>40000);assert.equal(errors.length,0);
    assert.equal(checks.duplicateIds.length,0);assert.equal(checks.brokenAnchors.length,0);
    if(file==='listening.html'){assert.equal(checks.chapters,12);assert.equal(checks.tables,0);}
    else assert(checks.tables>=5);
    await page.screenshot({path:path.join(shots,file.replace('.html','')+'-'+width+'-'+scheme+'.png')});
    await page.locator('nav a').first().focus();await page.keyboard.press('Enter');
    assert(new URL(page.url()).hash.length>1);
    if(file==='listening.html'&&width===390&&scheme==='light'){
      await page.locator('#chapter-3').scrollIntoViewIfNeeded();
      await page.screenshot({path:path.join(shots,'opportunities-mobile.png')});
      await page.locator('#chapter-1 h1').evaluate(e=>e.scrollIntoView({block:'start'}));
      await page.screenshot({path:path.join(shots,'opening-main-mobile.png')});
    }
    if(file==='reference-companion.html'&&width===390){
      const table=page.locator('.table-scroll').first();await table.scrollIntoViewIfNeeded();
      const scroll=await table.evaluate(e=>{e.scrollLeft=100;return {wide:e.scrollWidth>e.clientWidth,moved:e.scrollLeft>0};});
      assert(scroll.wide&&scroll.moved);
      await page.screenshot({path:path.join(shots,'companion-table-mobile.png')});
    }
    results.push({file,viewport:[width,height],scheme,...checks,keyboard_toc:'pass',page_errors:errors});
    await page.close();
  }
  await writeFile(path.join(edition,'research','browser-validation.json'),JSON.stringify({engine:'Microsoft Edge via Playwright',results},null,2)+'\n');
  console.log(JSON.stringify(results.map(r=>({file:r.file,viewport:r.viewport,scheme:r.scheme,chapters:r.chapters,tables:r.tables,checks:'pass'}))));
} finally {await browser.close();}
