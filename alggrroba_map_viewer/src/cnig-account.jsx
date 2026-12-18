import React, { useEffect, useState } from "react";
import { api } from "./eco.js";

// Map import and a terrain study can both be open. The browser UI only
// exchanges account status and never receives credentials or session data.
const changes = new EventTarget();

export function useCnig(token) {
  const [status, setStatus] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [revision, refresh] = useState(0);
  useEffect(() => {
    if (!token) { setStatus(null); setError(""); return; }
    if (pending) return;
    const controller = new AbortController();
    const changed = () => refresh(v => v + 1);
    let timer;
    async function check() {
      try {
        const next = await api("cnig-status", {}, token, controller.signal);
        if (controller.signal.aborted) return;
        setStatus(next);
        if (next.state === "connecting") timer = setTimeout(check, 1200);
      } catch (e) {
        if (!controller.signal.aborted) { setError(e.message); setStatus(null); }
      }
    }
    changes.addEventListener("refresh", changed);
    check();
    return () => {
      controller.abort();
      clearTimeout(timer);
      changes.removeEventListener("refresh", changed);
    };
  }, [token, pending, revision]);

  async function act(action) {
    setError("");
    if (action === "refresh") { refresh(v => v + 1); return; }
    setPending(true);
    try {
      setStatus(await api("cnig-" + action, {}, token));
      changes.dispatchEvent(new Event("refresh"));
    } catch (e) {
      setError(e.message);
    } finally { setPending(false); }
  }
  const connecting = status?.state === "connecting";
  return { status, pending, connecting, error, act,
    canDownload: !!status?.available && !status.expired && !pending && !connecting };
}

export function CnigAccount({ account, compact, needsAuth, disabled }) {
  const { status, pending, connecting, error, act } = account;
  const connected = status?.connected;
  const issue = error || status?.error || (status?.available === false && status.reason);
  const signInRequired = needsAuth || status?.expired;
  const label = connecting ? "Signing in…" : !status ? (error ? "Unavailable" : "Checking…")
    : connected ? "Session saved" : !status.available ? "Unavailable" : signInRequired ? "Sign-in required" : "Guest";
  return <div className="cnig-account">
    <div className={compact ? "lidar-row" : "import-card-heading"}>
      {compact ? <strong>CNIG</strong> : <h3>CNIG · 0.5 m terrain</h3>}
      <span role="status" className="import-state" data-state={connecting ? "running" : connected ? "saved" : "idle"}>{label}</span>
    </div>
    {connecting ? <p className="import-range">Keep the new window open. CNIG can take a few minutes to respond.
      {" "}Sign in only on centrodedescargas.cnig.es. The window closes after sign-in.</p>
      : !compact && <p className="import-range">Local terrain downloads missing survey sheets when you start an analysis.
        {" "}{connected ? "CNIG checks your saved sign-in on the next transfer. Disconnect removes it from this computer and keeps downloaded maps."
          : "Sign in directly with CNIG to continue beyond the guest limit. Your session is encrypted on this computer."}</p>}
    {compact && connected && !connecting && <p>CNIG checks the saved sign-in on download. Reconnect only if asked.</p>}
    {issue && <p role="alert" className={compact ? "eco-caution" : "import-notice"}>{issue}</p>}
    <div className={compact ? "lidar-actions" : "import-actions"}>
      {connecting ? <button type="button" disabled={pending} onClick={() => act("cancel")}>Cancel sign-in</button> : <>
        {status?.available && <button type="button" className={compact ? undefined : "import-start"}
          disabled={pending || disabled} onClick={() => act("connect")}>{connected || signInRequired ? "Reconnect" : "Connect account"}</button>}
        {connected && <button type="button" disabled={pending || disabled} onClick={() => act("disconnect")}>Disconnect</button>}
        {(error || status?.available === false) && <button type="button" disabled={pending} onClick={() => act("refresh")}>Retry connection</button>}
      </>}
    </div>
  </div>;
}
