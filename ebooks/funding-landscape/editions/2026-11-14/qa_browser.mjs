import { chromium } from 'file:///C:/Users/JanEngelke/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import { mkdir, writeFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';

const edition = 'C:/Users/JanEngelke/git_private/algarroba_db/ebooks/funding-landscape/editions/2026-11-14';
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
    const errors=[]; page.on('pageerror',e=>errors.push(String(e)));
    await page.goto(pathToFileURL(path.join(edition,file)).href,{waitUntil:'load'});
    const before=await page.evaluate(()=>({title:document.title,width:innerWidth,
      scrollWidth:document.documentElement.scrollWidth,chapters:document.querySelectorAll('section.chapter').length,
      headings:document.querySelectorAll('h1').length,tables:document.querySelectorAll('table').length,
      textLength:document.body.innerText.length,lang:document.documentElement.lang}));
    assert.equal(before.lang,'en'); assert(before.scrollWidth<=width+1,JSON.stringify(before));
    assert(before.textLength>(file==='listening.html'?80000:15000)); assert.equal(errors.length,0);
    if(file==='listening.html') assert.equal(before.chapters,20);
    else assert.equal(before.tables,6);
    const stem=file.replace('.html','')+'-'+width+'-'+scheme;
    await page.screenshot({path:path.join(shots,stem+'.png')});
    await page.locator('nav a').first().focus(); await page.keyboard.press('Enter');
    assert(new URL(page.url()).hash.length>1);
    if(file==='listening.html'&&width===390&&scheme==='light') {
      await page.locator('#chapter-18').scrollIntoViewIfNeeded();
      await page.screenshot({path:path.join(shots,'drone-development-mobile.png')});
    }
    if(file==='reference-companion.html'&&width===390) {
      const table=page.locator('.table-scroll').first(); await table.scrollIntoViewIfNeeded();
      const scroll=await table.evaluate(e=>{const before=e.scrollLeft; e.scrollLeft=100; return {wide:e.scrollWidth>e.clientWidth,moved:e.scrollLeft>before};});
      assert(scroll.wide&&scroll.moved);
      await page.screenshot({path:path.join(shots,'companion-table-mobile.png')});
    }
    results.push({file,viewport:[width,height],scheme,...before,keyboard_toc:'pass',page_errors:errors});
    await page.close();
  }
  await writeFile(path.join(edition,'research','browser-validation.json'),JSON.stringify({engine:'Microsoft Edge via Playwright',results},null,2)+'\n');
  console.log(JSON.stringify(results,null,2));
} finally {
  await Promise.race([browser.close(),new Promise(resolve=>setTimeout(resolve,2000))]);
}
process.exit(0);
