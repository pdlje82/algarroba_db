// From the viewer root, run node docs/layer-analysis-poster/render.mjs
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
const base = "Algarroba-layers-and-analysis";
const { municipalities } = JSON.parse(await readFile(local("../../src/study-boundaries.json"),"utf8"));
const areas = municipalities.filter(m => m.proposed);
const mainland = m => m.polygons.filter(p => p[0][0][1] > 4_040_000);
const source = areas.flatMap(m => mainland(m).flat(2));
const x0 = Math.min(...source.map(p => p[0])), x1 = Math.max(...source.map(p => p[0]));
const y0 = Math.min(...source.map(p => p[1])), y1 = Math.max(...source.map(p => p[1]));
const scale = Math.min(544 / (x1 - x0), 263 / (y1 - y0));
const pos = ([x,y]) => [+(338 + (x-(x0+x1)/2)*scale).toFixed(1), +(26 + (y1-y)*scale).toFixed(1)];
const pathData = rings => rings.map(ring => {
  const points = ring.map(p => pos(p).join(",")).filter((p,i,l) => !i || p !== l[i-1]);
  return "M" + points.join(" ") + "Z";
}).join("");

const annotations = new Map([
  ["Trevélez",[34,85,"start"]], ["Sorbas",[623,59,"end"]], ["El Ejido",[178,311,"end"]], ["Níjar",[626,213,"end"]],
]);
let map = '<svg width="676" height="335" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 676 335"><title>Alpujarra–Andarax municipal boundaries, mainland, IGN</title>';
map += '<defs><pattern id="grid" width="48" height="48" patternUnits="userSpaceOnUse"><path d="M48 0H0V48" stroke="#255051" stroke-width="1.1" fill="none"/></pattern></defs>';
map += '<rect width="676" height="335" fill="url(#grid)"/>';
for (const m of areas) for (const polygon of mainland(m)) {
  const fill = annotations.has(m.name) ? "#59ae91" : "#29695f";
  map += `<path fill="${fill}" fill-rule="evenodd" stroke="#bce2cc" stroke-width="0.85" stroke-linejoin="round" d="${pathData(polygon)}"/>`;
}
map += '<g font-family="Segoe UI, Arial" font-size="18" font-weight="600" fill="#ecf7e9">';
for (const [name,[x,y,anchor]] of annotations) {
  const [u,v] = pos(areas.find(m => m.name === name).center);
  const x2 = anchor === "start" ? x+5 : x-5;
  map += `<path stroke="#ffe098" stroke-width="1.6" fill="none" d="M${u} ${v}L${x2} ${y+(v>y?9:-21)}"/>`;
  map += `<circle cx="${u}" cy="${v}" r="5" stroke="#0a3334" stroke-width="2" fill="#ffe098"/>`;
  map += `<text x="${x}" y="${y}" text-anchor="${anchor}" stroke="#0a3334" stroke-width="4" paint-order="stroke">${name}</text>`;
}
map += '<text x="34" y="36" fill="#abe0c7" letter-spacing="1.8" font-size="15">ALPUJARRA–ANDARAX</text>';
map += '<text x="339" y="315" font-size="16" fill="#b9daca" text-anchor="middle">'+areas.length+' municipalities · IGN</text>';
map += `<path d="M539 300v8h${20000*scale}v-8m${-10000*scale} 0v8" stroke="#abdbce" stroke-width="2" fill="none"/><text x="${539+10000*scale}" y="294" font-size="16" text-anchor="middle" fill="#abdbce">20 km</text></g></svg>`;
await writeFile(local("municipalities.svg"), map);

const browser = await chromium.launch({channel:"msedge",headless:true});
try {
  const page = await browser.newPage({viewport:{width:1600,height:2263}, deviceScaleFactor:3.1});
  await page.route(/https?:.*/, route => route.abort());
  await page.goto(local("poster.html").href);
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all([...document.images].map(img => img.decode()));
  });
  const conflicts = await page.evaluate(() => {
    const issues = [];
    for (const el of document.querySelectorAll("header,.title,section,.head,.fields article,.row,.topic,.step,.sites article,.fogcols article,.insight,.refs,.call,footer")) {
      const area = el.getBoundingClientRect();
      for (const child of el.children) {
        const rect = child.getBoundingClientRect();
        if (rect.left<area.left-1 || rect.top<area.top-1 || rect.bottom>area.bottom+1 || rect.right>area.right+1)
          issues.push([el.className || el.nodeName,child.innerText?.trim().slice(0,55),Math.round(rect.bottom-area.bottom)]);
      }
    }
    return issues;
  });
  if (conflicts.length) throw Error("Overset elements "+JSON.stringify(conflicts));
  await writeFile(local(base+".png"), density(await page.screenshot()));
  const pdf = await page.pdf({path:output(base+".pdf"),preferCSSPageSize:true,printBackground:true});
  if (pdf.toString("latin1").match(/\/Type\s*\/Page\b/g)?.length !== 1) throw Error("Expected a single page.");
} finally { await browser.close(); }
