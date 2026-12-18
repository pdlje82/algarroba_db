// node tests/cnig-browser.mjs. All CNIG navigation and downloads are synthetic.
import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, rmdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright";
import { runPortal } from "../cnig_download.mjs";

const name = "MDT50CM-ETRS89-H30-1044-7-3-COB3-V1.tif";
const neighbour = name.replace("-7-3-", "-7-4-");
const login = '<a id="linkRegistrate" title="Iniciar sesión">Login</a>';
const logout = '<a title="Cerrar sesión">Exit</a>';
const row = (filename, id) => `<tr>
  <td>${filename}</td><td><a href="./detalleArchivo?sec=${id}">Ver detalles</a></td>
  <td><a id="linkDescDir_${id}" title="Descargar" href="./download/${id}">Get</a></td>
</tr>`;
const page = `<input id="keySearch"><button id="bFiltroArchSerie"
  onclick="if (document.querySelector('input').value === '${name}') document.querySelector('table').hidden=false">
  Aplicar filtros</button><table hidden>${row(neighbour, 1)}${row(name, 2)}</table>`;
const browser = await chromium.launch({
  channel: process.env.CNIG_TEST_BROWSER || "msedge", headless: true,
  args: ["--disable-crash-reporter", "--disable-crashpad"],
});
const folder = await mkdtemp(join(tmpdir(), "cnig-test-"));
const cancel = join(folder, "cancel");
const request = {action: "download", name, destination: join(folder, "tile.part"), cancel};
const hits = [];
function fakePortal(html, returnedName = name) {
  return {
    async newContext(options) {
      const context = await browser.newContext(options);
      await context.addCookies([{name: "other", value: "private", domain: "third.invalid", path: "/"}]);
      await context.route("**/*", route => {
        const url = new URL(route.request().url());
        hits.push(url.pathname);
        if (url.pathname.endsWith("/download/2")) {
          return route.fulfill({ contentType: "application/octet-stream", body: "test raster",
            headers: {"Content-Disposition": `attachment; filename="${returnedName}"`} });
        }
        return route.fulfill({ contentType:"text/html; charset=utf-8",
          body: '<script>document.cookie="test=only;path=/";localStorage.setItem("other","private")</script>' + html });
      });
      return context;
    },
  };
}
try {
  const signedIn = await runPortal(fakePortal(login + '<h1>Mi Cuenta</h1><input type=password>' +
    `<script>setTimeout(()=>document.body.innerHTML='${logout}', 300)</script>`), {action:"connect", cancel});
  assert.equal(signedIn.session.guest, false);
  assert.deepEqual(signedIn.session.cookies.map(c => c.name), ["test"]);
  assert.deepEqual(signedIn.session.origins, []);
  await assert.rejects(runPortal(fakePortal(login + page), {...request, session: signedIn.session}), {code:"auth"});
  const result = await runPortal(fakePortal('<a title="Sign out">Exit</a>' + page), {...request, session: signedIn.session});
  assert.equal(result.sec, "2");
  assert.equal(await readFile(request.destination, "utf8"), "test raster");
  assert.equal(result.session.guest, false);
  await rm(request.destination);
  const guest = await runPortal(fakePortal(login + page), request);
  assert.equal(guest.session.guest, true);
  assert.ok(!hits.includes("/CentroDescargas/download/1"));
  await rm(request.destination);
  await assert.rejects(runPortal(fakePortal(login + page, neighbour), request), {code:"unavailable"});
  await assert.rejects(readFile(request.destination), {code:"ENOENT"});
  await assert.rejects(runPortal(fakePortal(login + '<input type=password>'), request), {code:"auth"});
  const limit = page.replace('href="./download/2"', 'onclick="document.body.innerHTML=\'Debe registrarse para continuar\'"');
  await assert.rejects(runPortal(fakePortal(login + limit), {...request, session: guest.session}), {code:"auth"});
  await writeFile(cancel, "");
  await assert.rejects(runPortal(fakePortal(login + '<h1>Mi Cuenta</h1>'), {action:"connect",cancel}), {code:"cancelled"});
  assert.equal(browser.contexts().length, 0);
  console.log("CNIG offline browser checks passed");
} finally {
  await browser.close();
  await rm(cancel, {force:true});
  await rm(request.destination, {force:true});
  await rmdir(folder);
}
