// One private stdin/stdout exchange with the local worker. Never print raw browser
// errors, page text or session state to logs. Use a fresh browser for each action.
import { existsSync } from "node:fs";
import { isAbsolute } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = "https://centrodedescargas.cnig.es/CentroDescargas/";
const catalogue = root + "modelo-digital-terreno-mdt50cm";
const sheet = /^MDT50CM-ETRS89-H30-\d{4}-[1-8]-[1-8]-COB3-V\d+\.tif$/i;

class PortalError extends Error {
  constructor(code, message) { super(message); this.code = code; }
}
const signIn = () => new PortalError("auth", "CNIG requires sign-in or verification. Connect your account and retry.");
const stopped = () => new PortalError("cancelled", "CNIG connection stopped.");

// Only retain portal cookies, including the anonymous session for CNIG's guest
// limit. Never capture the login form, browser profile or third-party storage.
function portalCookies(cookies) {
  return cookies.filter(c => /^\.?(centrodedescargas\.)?cnig\.es$/i.test(c.domain));
}

// Runs in the browser. The public registration page also has a “Mi Cuenta”
// heading. Only an authenticated control in the portal counts as success.
function signedIn() {
  if (location.origin !== "https://centrodedescargas.cnig.es" || document.readyState === "loading") return false;
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
  if ([...document.querySelectorAll('#linkRegistrate, input[type="password"]')].some(visible)) return false;
  const controls = document.querySelectorAll('a, button, [role="menuitem"], [title], [aria-label]');
  const label = /^(cerrar sesi[oó]n|desconectar|log\s?out|sign out|mi (cuenta|perfil)|my (account|profile))$/i;
  return [...controls].some(el => {
    if (!visible(el)) return false;
    return /logout|cerrarsesion|miperfil|micuenta/i.test(el.id + " " + (el.getAttribute("href") || "")) ||
      [el.title, el.getAttribute("aria-label"), el.textContent].some(v => label.test(v?.trim()));
  });
}

// Show progress in the empty tab while the first HTTPS response is pending.
// Never add controls or scripts to CNIG's own pages.
function waitingPage(retry) {
  return `<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>${retry ? "Retrying" : "Connecting to"} CNIG · Algarroba</title>
    <style>
      body {margin:0;min-height:100vh;display:grid;place-items:center;background:#091520;
        color:#c6d9ea;font:16px/1.55 system-ui,sans-serif}
      main {max-width:29rem;margin:1.5rem}
      strong, b {color:#81d9ff} strong {font-size:13px;letter-spacing:.08em}
      h1 {margin:.4rem 0 1rem;color:#f2f7fc;font-size:1.75rem}
      progress {width:100%;height:8px;accent-color:#77d6bf}
      small {color:#a7bfd6}
    </style>
    <main>
      <strong>ALGARROBA · MAP VIEWER</strong>
      <h1>${retry ? "Retrying the connection to CNIG…" : "Connecting to CNIG…"}</h1>
      <progress aria-label="Waiting for CNIG"></progress>
      <p>${retry ? "The first connection failed. This is the last attempt." : "CNIG can take a few minutes to respond."}
        Leave this window open until the sign-in page appears.</p>
      <p>Enter your details only on <b>centrodedescargas.cnig.es</b>.</p>
      <small><span id="elapsed">0</span> s elapsed · Close this window to cancel.</small>
    </main>
    <script>
      const start = Date.now();
      setInterval(() => document.getElementById("elapsed").textContent = Math.floor((Date.now() - start) / 1000), 1000);
    </script></html>`;
}

async function openSignIn(page) {
  // Retry only the initial GET, before any form has appeared. A cold CNIG
  // connection can take several minutes, so allow longer on the second try.
  for (const [attempt, timeout] of [45000, 210000].entries()) {
    if (attempt) {
      // Back off and let Chromium finish committing its network error page.
      await delay(1500);
      if (page.isClosed()) throw stopped();
      await page.goto("about:blank", {timeout: 5000});
    }
    await page.setContent(waitingPage(attempt));
    try {
      return await page.goto(root + "registrate", {waitUntil: "commit", timeout});
    } catch (error) {
      // Chromium can abort the navigation before Playwright emits "close".
      if (page.isClosed() || error.name === "TargetClosedError" || /net::ERR_ABORTED/.test(error.message)) throw stopped();
      const timedOut = error.name === "TimeoutError" || /net::ERR_(CONNECTION_)?TIMED_OUT/.test(error.message);
      const reset = /net::ERR_(CONNECTION_(RESET|CLOSED|ABORTED)|EMPTY_RESPONSE|NETWORK_CHANGED)/.test(error.message);
      if (!attempt && (timedOut || reset)) continue;
      const reason = timedOut ? "CNIG did not respond in time." : reset ? "The connection to CNIG was interrupted."
        : /net::ERR_(CERT_|SSL_)/.test(error.message) ? "The browser could not verify the secure connection to CNIG."
        : "The browser could not reach centrodedescargas.cnig.es.";
      throw new PortalError("failed", reason + " Check your connection and try signing in again later.");
    }
  }
}

async function findDownload(page, name) {
  await page.locator("#keySearch").fill(name);
  await page.locator("#bFiltroArchSerie").click();
  // The full filename search also returns neighbouring sheets. Scope the
  // download action to one exact cell and check its matching catalogue ID.
  const row = page.getByRole("row").filter({has: page.getByRole("cell", { name, exact: true })});
  await row.first().waitFor({state: "visible", timeout: 75000}).catch(e => {
    if (e.name !== "TimeoutError") throw e;
    throw new PortalError("unavailable", "CNIG did not list the requested edition. Recheck the index or import the sheet manually.");
  });
  if (await row.count() !== 1) throw new PortalError("unavailable", "Multiple CNIG records match this sheet.");
  const href = await row.locator('a[href*="detalleArchivo?sec="]').getAttribute("href");
  const details = new URL(href, catalogue);
  const sec = details.searchParams.get("sec");
  if (details.origin + details.pathname !== root + "detalleArchivo" || !/^\d+$/.test(sec)) {
    throw new PortalError("unavailable", "Cannot verify the CNIG sheet record.");
  }
  return { sec, link: row.locator("#linkDescDir_" + sec) };
}

async function fetchFile(page, {name, destination}, progress) {
  const {link, sec} = await findDownload(page, name);
  progress("Waiting for the CNIG download");
  const [file] = await Promise.all([
    page.waitForEvent("download", {timeout: 180000}),
    link.click(),
  ]);
  if (file.suggestedFilename().toLowerCase() !== name.toLowerCase()) {
    await file.cancel();
    throw new PortalError("unavailable", "CNIG returned a different filename. The sheet was rejected.");
  }
  progress("Downloading the CNIG GeoTIFF");
  await file.saveAs(destination);
  return sec;
}

// A stalled navigation can also block context shutdown. Let the browser-level
// close take over so the Python worker can release the connection lock.
async function closeContext(context) {
  let timer;
  try {
    await Promise.race([
      context.close().catch(() => {}),
      new Promise(resolve => { timer = setTimeout(resolve, 3000); }),
    ]);
  } finally { clearTimeout(timer); }
}

// The browser is injected for fully offline tests with every request intercepted.
export async function runPortal(browser, request, progress = () => {}) {
  const login = request.action === "connect";
  const session = login ? null : request.session;
  const context = await browser.newContext({
    locale: "es-ES", acceptDownloads: !login,
    storageState: session ? {cookies: portalCookies(session.cookies), origins: []} : undefined,
  });
  const page = await context.newPage();
  page.setDefaultTimeout(30000);
  let interval, deadline;
  try {
    const interrupt = new Promise((_, reject) => {
      interval = setInterval(() => { if (existsSync(request.cancel)) reject(stopped()); }, 350);
      deadline = setTimeout(() => reject(new PortalError("failed",
        login ? "Sign-in timed out. Connect again." : "CNIG transfer timed out. Retry the download.")),
        (login ? 10 : 18) * 60000);
      page.once("close", () => reject(stopped()));
      if (!login) page.on("dialog", dialog => { reject(signIn()); dialog.dismiss().catch(() => {}); });
    });
    const visit = async () => {
      progress(login ? "Connecting to CNIG" : "Looking up the exact CNIG sheet");
      const response = login ? await openSignIn(page) : await page.goto(catalogue, {
        waitUntil: "domcontentloaded", timeout: 210000,
      });
      if ([401,403].includes(response?.status())) {
        if (login) throw new PortalError("failed", "CNIG declined the connection. Try signing in again later.");
        throw signIn();
      }
      if (!response?.ok() || !page.url().startsWith(root)) throw new PortalError("failed", "CNIG is unavailable. Try again later.");
      let sec;
      if (login) {
        await page.waitForFunction(() => document.body?.innerText.trim().length > 0, undefined, {timeout: 45000})
          .catch(error => {
            if (error.name !== "TimeoutError") throw error;
            throw new PortalError("failed", "CNIG returned an empty sign-in page. Try again later.");
          });
        progress("Sign in on the CNIG page in the new browser window");
        await page.waitForFunction(signedIn, undefined, {timeout: 0, polling: 500});
      } else {
        if (session && !session.guest) {
          // A slow header can render after DOMContentLoaded.
          await page.waitForFunction(signedIn, undefined, {timeout: 10000, polling: 300}).catch(e => {
            if (e.name === "TimeoutError") throw signIn();
            throw e;
          });
        }
        // The invisible reCAPTCHA badge is always present. Interrupt only for a
        // visible challenge, login form, or quota notice during lookup or transfer.
        const blocked = page.locator('input[type=password], iframe[src*="recaptcha"][src*="bframe"]')
          .or(page.getByText(/debe(s)? (registrar|iniciar sesi[oó]n)|l[ií]mite de (descargas|ficheros)|download limit|must (register|log in)/i))
          .filter({visible: true}).first();
        sec = await Promise.race([
          blocked.waitFor({timeout: 0}).then(() => { throw signIn(); }),
          fetchFile(page, request, progress),
        ]);
      }
      const cookies = portalCookies(await context.cookies(catalogue));
      const guest = !login && (!session || session.guest === true);
      if (!guest && !cookies.length) throw signIn();
      return {type: "ok", sec, session: {cookies, origins: [], guest}};
    };
    return await Promise.race([interrupt, visit()]);
  } finally {
    clearInterval(interval);
    clearTimeout(deadline);
    await closeContext(context);
  }
}

async function launch(headless) {
  const { chromium } = await import("playwright").catch(() => {
    throw new PortalError("unavailable", "Run npm ci in the map viewer folder to install Playwright.");
  });
  for (const channel of ["msedge", "chrome"]) {
    try { return await chromium.launch({channel, headless, chromiumSandbox: true, timeout: 20000}); }
    catch { /* Try the other installed browser. */ }
  }
  throw new PortalError("unavailable", "Cannot start Microsoft Edge or Chrome for CNIG. Check your browser installation.");
}

async function main() {
  // Refuse to send secret-bearing output to an interactive console.
  if (process.stdin.isTTY || process.stdout.isTTY) return;
  const write = data => process.stdout.write(JSON.stringify(data) + "\n");
  let browser;
  try {
    let input = "";
    process.stdin.setEncoding("utf8");
    for await (const chunk of process.stdin) input += chunk;
    const job = JSON.parse(input);
    if (!isAbsolute(job.cancel) || !["connect", "download"].includes(job.action) ||
      (job.action === "download" && (!sheet.test(job.name) || !isAbsolute(job.destination) ||
        !job.destination.endsWith(".part") || existsSync(job.destination)))) {
      throw new PortalError("failed", "Invalid CNIG download request.");
    }
    if (existsSync(job.cancel)) throw stopped();
    browser = await launch(job.action === "download");
    write(await runPortal(browser, job, label => write({type: "progress", label})));
  } catch (e) {
    const error = e instanceof PortalError ? e : new PortalError("failed", "Could not complete the CNIG request. Check the portal and retry.");
    write({type: "error", code: error.code, message: error.message});
  } finally {
    // The result is already on the private pipe. Don't leave the viewer
    // waiting for its 11-minute watchdog if the browser stops responding.
    setTimeout(() => process.exit(process.exitCode ?? 0), 8000).unref();
    await browser?.close().catch(() => {});
  }
}

if (import.meta.main ?? (process.argv[1] === fileURLToPath(import.meta.url))) await main();
