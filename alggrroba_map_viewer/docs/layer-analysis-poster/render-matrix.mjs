// From the viewer root, run node docs/layer-analysis-poster/render-matrix.mjs
// Requires the project's Playwright install and Edge. No network access.
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { crc32 } from "node:zlib";

// Tag the PNG with its A2 print density without resampling any pixels.
function density(png) {
  const size = Buffer.alloc(21);
  size.writeUInt32BE(9);
  size.write("pHYs",4);
  size.writeUInt32BE(11811,8);
  size.writeUInt32BE(11811,12);
  size[16] = 1;
  size.writeUInt32BE(crc32(size.subarray(4,17)),17);
  let position = 8;
  while (png.toString("ascii",position+4,position+8) !== "IDAT") {
    const next = position + png.readUInt32BE(position) + 12;
    if (png.toString("ascii",position+4,position+8) === "pHYs")
      return Buffer.concat([png.subarray(0,position),size,png.subarray(next)]);
    position = next;
  }
  return Buffer.concat([png.subarray(0,position),size,png.subarray(position)]);
}

const local = file => new URL(file, import.meta.url);
const output = file => fileURLToPath(local(file));
const base = "Algarroba-layer-matrix";
const browser = await chromium.launch({channel:"msedge",headless:true});
try {
  const page = await browser.newPage({viewport:{width:1600,height:2263}, deviceScaleFactor:3.1});
  await page.route(/https?:.*/, route => route.abort());
  await page.goto(local("matrix.html").href);
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all([...document.images].map(img => img.decode()));
  });
  const conflicts = await page.evaluate(() => {
    const issues = [];
    for (const el of document.querySelectorAll("header,.title,section,footer,article,main")) {
      const area = el.getBoundingClientRect();
      for (const child of el.children) {
        const rect = child.getBoundingClientRect();
        if (rect.left<area.left-1 || rect.top<area.top-1 || rect.bottom>area.bottom+1 || rect.right>area.right+1)
          issues.push([el.className || el.nodeName,child.innerText?.trim().slice(0,55),Math.round(rect.bottom-area.bottom)]);
      }
    }
    for (const row of document.querySelectorAll("tr.line")) {
      if(row.offsetHeight > 77) issues.push([row.cells[0].innerText,row.offsetHeight]);
    }
    return issues;
  });
  if (conflicts.length) throw Error("Overset elements "+JSON.stringify(conflicts));
  await writeFile(local(base+".png"), density(await page.screenshot()));
  const pdf = await page.pdf({path:output(base+".pdf"),preferCSSPageSize:true,printBackground:true,tagged:true});
  if (pdf.toString("latin1").match(/\/Type\s*\/Page\b/g)?.length !== 1) throw Error("Expected a single page.");
} finally { await browser.close(); }
