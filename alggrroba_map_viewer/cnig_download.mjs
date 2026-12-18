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
const signIn = () => new PortalError("auth", "CNIG requires sign-in or verification. Connect your account, then retry the download.");
const stopped = () => new PortalError("cancelled", "CNIG connection stopped.");

// Never forward a Playwright message, URL, website text or stack trace. A
// controlled description and the current operation are safe for the job log.
const retry = "Wait a few minutes, then select Download & analyse.";
function browserFailure(error) {
  if (error instanceof PortalError) return error;
  const message = String(error?.message ?? "");
  const net = message.match(/\bnet::(ERR_[A-Z0-9_]+)\b/)?.[1];
  if (net === "ERR_EMPTY_RESPONSE") {
    return new PortalError("failed", "The connection closed without a response (ERR_EMPTY_RESPONSE).\n" + retry);
  }
  if (["ERR_CONNECTION_CLOSED","ERR_CONNECTION_RESET","ERR_NETWORK_CHANGED","ERR_CONNECTION_ABORTED"].includes(net)) {
    return new PortalError("failed", "The connection was interrupted (" + net + ").\n" + retry);
  }
  if (net === "ERR_NAME_NOT_RESOLVED" || net === "ERR_INTERNET_DISCONNECTED" || net === "ERR_CONNECTION_REFUSED") {
    return new PortalError("failed", "Cannot reach CNIG (" + net + ").\nCheck your connection and try opening the CNIG catalogue.");
  }
  if (/^ERR_(CERT_|SSL_)/.test(net)) {
    return new PortalError("unavailable", "The browser could not verify the secure connection to CNIG.\nCheck the computer clock and try again later.");
  }
  if (error?.name === "TimeoutError" || net?.endsWith("TIMED_OUT")) {
    return new PortalError("failed", "CNIG did not respond in time.\n" + retry);
  }
  if (/\b(ENOSPC|FILE_NO_SPACE)\b/.test(message)) {
    return new PortalError("unavailable", "The download ran out of disk space.\nFree space on the Windows temporary drive and map drive, then retry.");
  }
  if (/\b(EPERM|EACCES|FILE_ACCESS_DENIED)\b/.test(message)) {
    return new PortalError("unavailable", "Windows denied access to the download file.\nCheck write access to the map and temporary folders.");
  }
  if (error?.name === "TargetClosedError" || message.includes("browser has been closed")) {
    return new PortalError("failed", "The browser closed before the request finished.\nCheck Edge or Chrome and try again.");
  }
  if (message.includes("strict mode violation")) {
    return new PortalError("unavailable", "More than one catalogue control matched.\nUse Survey files to download the exact sheet manually.");
  }
  return new PortalError("failed", "The browser could not finish this step.\nCheck the CNIG catalogue. If it opens, use Survey files to import the sheet manually.");
}

function httpFailure(status) {
  if (status === 401) return new PortalError("auth", "CNIG requested sign-in (HTTP 401).\nSelect Reconnect, then retry the download.");
  if (status === 429) return new PortalError("unavailable",
    "CNIG limited requests (HTTP 429).\nWait before retrying. Your saved sign-in is unchanged.");
  if (status === 403) return new PortalError("unavailable",
    "CNIG denied access (HTTP 403).\nCheck the catalogue in your browser. Reconnect if CNIG asks you to sign in.");
  if (status >= 500) return new PortalError("failed", "CNIG reported a server error (HTTP " + status + ").\n" + retry);
  return new PortalError("unavailable", "CNIG returned HTTP " + status + ".\nCheck the sheet in the catalogue or use Survey files to import it manually.");
}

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
      const reason = timedOut ? "CNIG did not respond in time."
        : /net::ERR_EMPTY_RESPONSE/.test(error.message) ? "The connection closed without a response (ERR_EMPTY_RESPONSE)."
        : reset ? "The connection to CNIG was interrupted."
        : /net::ERR_(CERT_|SSL_)/.test(error.message) ? "The browser could not verify the secure connection to CNIG."
        : "The browser could not reach centrodedescargas.cnig.es.";
      throw new PortalError("failed", reason + " Check your connection and try signing in again later.");
    }
  }
}

async function findDownload(page, name, step) {
  step("Searching the CNIG catalogue");
  await page.locator("#keySearch").fill(name);
  await page.locator("#bFiltroArchSerie").click();
  // The full filename search also returns neighbouring sheets. Scope the
  // download action to one exact cell and check its matching catalogue ID.
  const row = page.getByRole("row").filter({has: page.getByRole("cell", { name, exact: true })});
  await row.first().waitFor({state: "visible", timeout: 75000}).catch(e => {
    if (e.name !== "TimeoutError") throw e;
    throw new PortalError("unavailable", "No exact sheet appeared within 75 seconds.\nCheck the filename in the catalogue or import the sheet manually.");
  });
  step("Checking the matching CNIG sheet");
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
  const {link, sec} = await findDownload(page, name, progress);
  progress("Waiting for the CNIG download");
  const [file] = await Promise.all([
    page.waitForEvent("download", {timeout: 180000}),
    link.click(),
  ]);
  if (file.suggestedFilename().toLowerCase() !== name.toLowerCase()) {
    await file.cancel();
    throw new PortalError("unavailable", "CNIG returned a different filename. The sheet was rejected.");
  }
  progress("Receiving the CNIG terrain file");
  const failure = await file.failure();
  if (failure) throw new Error(failure);
  progress("Saving the CNIG terrain file");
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
  let context, interval, deadline, stage = "Starting the CNIG browser";
  function step(label) {
    stage = label;
    progress(label);
  }
  try {
    context = await browser.newContext({
      locale: "es-ES", acceptDownloads: !login,
      storageState: session ? {cookies: portalCookies(session.cookies), origins: []} : undefined,
    });
    const page = await context.newPage();
    page.setDefaultTimeout(30000);
    const interrupt = new Promise((_, reject) => {
      interval = setInterval(() => { if (existsSync(request.cancel)) reject(stopped()); }, 350);
      deadline = setTimeout(() => reject(new PortalError("failed",
        login ? "Sign-in timed out. Connect again." : "CNIG transfer timed out. Retry the download.")),
        (login ? 10 : 18) * 60000);
      page.once("close", () => reject(login ? stopped() : new PortalError("failed", "The download browser closed unexpectedly. Check Edge or Chrome and retry.")));
      if (!login) {
        page.on("dialog", dialog => {
          const auth = /registrar|iniciar sesi[oó]n|l[ií]mite de (descargas|ficheros)|captcha|sign in|log in|download limit/i.test(dialog.message());
          reject(auth ? signIn() : new PortalError("unavailable", "CNIG displayed a notice instead of the sheet.\nOpen the catalogue in your browser and check the download."));
          dialog.dismiss().catch(() => {});
        });
        // A download can turn into an HTTP error page instead of a file.
        // Ignore unrelated resources such as analytics and thumbnails.
        page.on("response", response => {
          if (response.status() >= 400 && response.url().startsWith(root) &&
              response.request().isNavigationRequest() && response.frame() === page.mainFrame()) {
            reject(httpFailure(response.status()));
          }
        });
      }
    });
    const visit = async () => {
      step(login ? "Connecting to CNIG" : "Opening the CNIG 0.5 m catalogue");
      const response = login ? await openSignIn(page) : await page.goto(catalogue, {
        waitUntil: "domcontentloaded", timeout: 210000,
      });
      if (!response?.ok()) {
        if (!response) throw new PortalError("failed", "CNIG returned no page. Try again later.");
        if (!login) throw httpFailure(response.status());
        throw new PortalError("failed", "CNIG declined the connection (HTTP " + response.status() + "). Try signing in again later.");
      }
      if (!page.url().startsWith(root)) throw new PortalError("unavailable", "CNIG redirected outside its portal. Check the official site before retrying.");
      let sec;
      if (login) {
        await page.waitForFunction(() => document.body?.innerText.trim().length > 0, undefined, {timeout: 45000})
          .catch(error => {
            if (error.name !== "TimeoutError") throw error;
            throw new PortalError("failed", "CNIG returned an empty sign-in page. Try again later.");
          });
        step("Sign in on the CNIG page in the new browser window");
        await page.waitForFunction(signedIn, undefined, {timeout: 0, polling: 500});
      } else {
        if (session && !session.guest) {
          step("Checking the saved CNIG sign-in");
          // A slow header or a maintenance page is not evidence of expiry.
          await page.waitForFunction(signedIn, undefined, {timeout: 10000, polling: 300}).catch(async e => {
            if (e.name !== "TimeoutError") throw e;
            if (await page.locator('#linkRegistrate, input[type="password"]').filter({visible:true}).count()) throw signIn();
            throw new PortalError("failed", "CNIG did not show an account status within 10 seconds.\nYour saved sign-in is unchanged. Check the catalogue and retry.");
          });
        }
        // The invisible reCAPTCHA badge is always present. Interrupt only for a
        // visible challenge, login form, or quota notice during lookup or transfer.
        const blocked = page.locator('input[type=password], iframe[src*="recaptcha"][src*="bframe"]')
          .or(page.getByText(/debe(s)? (registrar|iniciar sesi[oó]n)|l[ií]mite de (descargas|ficheros)|download limit|must (register|log in)/i))
          .filter({visible: true}).first();
        sec = await Promise.race([
          blocked.waitFor({timeout: 0}).then(() => { throw signIn(); }),
          fetchFile(page, request, step),
        ]);
      }
      step("Checking the CNIG session after " + (login ? "sign-in" : "download"));
      const cookies = portalCookies(await context.cookies(catalogue));
      const guest = !login && (!session || session.guest === true);
      if (!guest && !cookies.length) throw signIn();
      return {type: "ok", sec, session: {cookies, origins: [], guest}};
    };
    return await Promise.race([interrupt, visit()]);
  } catch (error) {
    if (login) {
      if (error instanceof PortalError) throw error;
      throw new PortalError("failed", "The CNIG sign-in window could not complete this step. Close it and try connecting again.\n" + stage);
    }
    const problem = browserFailure(error);
    if (problem.code === "cancelled") throw problem;
    throw new PortalError(problem.code, stage + "\n" + problem.message);
  } finally {
    clearInterval(interval);
    clearTimeout(deadline);
    if (context) await closeContext(context);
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
    const error = e instanceof PortalError ? e : new PortalError("unavailable", "Could not start the CNIG connector. Check Node.js and Edge or Chrome, then retry.");
    write({type: "error", code: error.code, message: error.message});
  } finally {
    // The result is already on the private pipe. Don't leave the viewer
    // waiting for its 11-minute watchdog if the browser stops responding.
    setTimeout(() => process.exit(process.exitCode ?? 0), 8000).unref();
    await browser?.close().catch(() => {});
  }
}

if (import.meta.main ?? (process.argv[1] === fileURLToPath(import.meta.url))) await main();
