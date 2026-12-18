// One private stdin/stdout exchange with the local worker. Never print raw browser
// errors, page text or session state to logs. Use a fresh browser for each action.
import { existsSync } from "node:fs";
import { isAbsolute } from "node:path";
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
  if (location.origin !== "https://centrodedescargas.cnig.es") return false;
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
  if ([...document.querySelectorAll('#linkRegistrate, input[type="password"]')].some(visible)) return false;
  const controls = document.querySelectorAll('a, button, [role="menuitem"], [title], [aria-label]');
  const label = /^(cerrar sesi[oó]n|desconectar|log\s?out|sign out|mi (cuenta|perfil)|my (account|profile))$/i;
  return [...controls].some(el => {
    return /logout|cerrarsesion|miperfil|micuenta/i.test(el.id + " " + (el.getAttribute("href") || "")) ||
      [el.title, el.getAttribute("aria-label"), el.textContent].some(v => label.test(v?.trim()));
  });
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
      deadline = setTimeout(() => reject(new PortalError(login ? "auth" : "failed",
        login ? "Sign-in timed out. Connect again." : "CNIG transfer timed out. Retry the download.")),
        (login ? 10 : 18) * 60000);
      page.once("close", () => reject(stopped()));
      if (!login) page.on("dialog", dialog => { reject(signIn()); dialog.dismiss().catch(() => {}); });
    });
    const visit = async () => {
      progress(login ? "Sign in on the CNIG page in the new browser window" : "Looking up the exact CNIG sheet");
      const response = await page.goto(login ? root + "registrate" : catalogue, {
        waitUntil: "domcontentloaded", timeout: 210000,
      });
      if ([401,403].includes(response?.status())) throw signIn();
      if (!response?.ok() || !page.url().startsWith(root)) throw new PortalError("failed", "CNIG is unavailable. Try again later.");
      let sec;
      if (login) {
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
    await context.close().catch(() => {});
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
    await browser?.close().catch(() => {});
  }
}

if (import.meta.main ?? (process.argv[1] === fileURLToPath(import.meta.url))) await main();
