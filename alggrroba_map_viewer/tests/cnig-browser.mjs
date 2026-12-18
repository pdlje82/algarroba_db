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
function fakePortal(html, returnedName = name, interceptPage, beforeNavigation) {
  return {
    async newContext(options) {
      const context = await browser.newContext(options);
      if (beforeNavigation) context.on("page", tab => {
        // Inspect before navigation. Chromium blocks page.title() during a pending GET.
        const navigate = tab.goto.bind(tab);
        tab.goto = async (url, options) => {
          if (url !== "about:blank") await beforeNavigation(tab, options);
          return navigate(url, options);
        };
      });
      await context.addCookies([{name: "other", value: "private", domain: "third.invalid", path: "/"}]);
      await context.route("**/*", route => {
        const url = new URL(route.request().url());
        hits.push(url.pathname);
        if (interceptPage && route.request().isNavigationRequest()) return interceptPage(route);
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
  const connect = {action:"connect", cancel};
  let attempts = 0;
  const slow = fakePortal("", name, route => {
    if (++attempts === 1) return route.abort("connectionreset");
    // Hidden menu items must not authenticate a page before the real sign-in.
    return route.fulfill({contentType:"text/html; charset=utf-8",body:
      `<div hidden>${logout}</div><h1>Mi Cuenta</h1><script>
        setTimeout(() => {document.cookie="verified=yes;path=/"; document.querySelector("div").hidden=false}, 500)
      </script>`});
  }, async tab => {
    assert.match(await tab.title(), attempts === 0 ? /Connecting to CNIG/ : /Retrying CNIG/);
    assert.ok(await tab.getByRole("progressbar").isVisible());
    assert.equal(await tab.locator("form, input").count(), 0);
  });
  const recovered = await runPortal(slow, connect);
  assert.equal(attempts, 2);
  assert.deepEqual(recovered.session.cookies.map(c => c.name), ["verified"]);
  const timeouts = [];
  const stalled = fakePortal("", name, () => {}, (tab, options) => {
    timeouts.push(options.timeout);
    options.timeout = 200;
  });
  await assert.rejects(runPortal(stalled, connect), {code:"failed", message:/did not respond in time/});
  assert.deepEqual(timeouts, [45000, 210000]);
  attempts = 0;
  await assert.rejects(runPortal(fakePortal("", name, route => {
    attempts++;
    return route.abort("connectionreset");
  }), connect), {code:"failed", message:/connection to CNIG was interrupted/});
  assert.equal(attempts, 2);
  attempts = 0;
  await assert.rejects(runPortal(fakePortal("", name, route => {
    attempts++;
    return route.fulfill({status:403, body:"private server response"});
  }), connect), {code:"failed", message:/^CNIG declined the connection/});
  assert.equal(attempts, 1);
  // Cancellation works even when no response headers have arrived.
  await assert.rejects(runPortal(fakePortal("", name, async () => {
    await writeFile(cancel, "");
  }), connect), {code:"cancelled"});
  await rm(cancel);
  await assert.rejects(runPortal(fakePortal("", name, route => route.request().frame().page().close()),
    connect), {code:"cancelled"});
  const signedIn = await runPortal(fakePortal(login + '<h1>Mi Cuenta</h1><input type=password>' +
    `<script>setTimeout(()=>document.body.innerHTML='${logout}', 300)</script>`), {action:"connect", cancel});
  assert.equal(signedIn.session.guest, false);
  assert.deepEqual(signedIn.session.cookies.map(c => c.name), ["test"]);
  assert.deepEqual(signedIn.session.origins, []);
  const saved = {...request,session:signedIn.session};
  for (const [status,code] of [[401,"auth"],[403,"unavailable"],[429,"unavailable"],[503,"failed"]]) {
    const unavailable = fakePortal("",name,route=>route.fulfill({status,body:"private server response"}));
    await assert.rejects(runPortal(unavailable,saved),error=>{
      assert.equal(error.code,code);
      assert.match(error.message,/Opening the CNIG 0.5 m catalogue/);
      assert.ok(error.message.includes("HTTP "+status));
      assert.doesNotMatch(error.message,/private server response/);
      return true;
    });
  }
  const empty = fakePortal("",name,null,()=>{
    throw new Error("page.goto: net::ERR_EMPTY_RESPONSE at https://private.test/?token=hidden");
  });
  await assert.rejects(runPortal(empty,saved),error=>{
    assert.equal(error.code,"failed");
    assert.match(error.message,/Opening the CNIG 0.5 m catalogue[\s\S]*ERR_EMPTY_RESPONSE[\s\S]*Download & analyse/);
    assert.doesNotMatch(error.message,/private|token|hidden/);
    return true;
  });
  const reset = fakePortal("",name,route=>route.abort("connectionreset"));
  await assert.rejects(runPortal(reset,saved),{code:"failed",message:/ERR_CONNECTION_RESET/});
  const changed = fakePortal(logout + page + '<input id="keySearch" value="sensitive text">');
  await assert.rejects(runPortal(changed,saved),{code:"unavailable",message:/Searching the CNIG catalogue[\s\S]*More than one/});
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
