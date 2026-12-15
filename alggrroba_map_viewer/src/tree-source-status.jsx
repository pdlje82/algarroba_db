import React, { useEffect, useState } from "react";
import { api } from "./eco.js";
import "./tree-source-status.css";

export function TreeSourceStatus({token}) {
  const [sources, setSources] = useState(null);
  const [unavailable, setUnavailable] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function resume() {
    setBusy(true);
    setError("");
    try { setSources(await api("tree-canopy-resume", {}, token)); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer;
    async function poll() {
      try {
        const status = await api("status", null, null, signal);
        if (signal.aborted) return;
        setSources(status.treeSources || {});
        setUnavailable(false);
      } catch {
        if (!signal.aborted) setUnavailable(true);
      }
      if (!signal.aborted) timer = setTimeout(poll, 15000);
    }
    poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);

  if (unavailable) return <small className="eco-caution" role="status">Regional input status unavailable. Checking again shortly.</small>;
  if (!sources?.canopy) return null;
  const { canopy, heightDownloading, heightReady, heightTiles = 0 } = sources;
  const years = [...(canopy.years || [])].sort();
  const active = ["running", "retrying"].includes(canopy.state);
  const problem = ["failed", "paused", "retrying"].includes(canopy.state);
  const height = heightDownloading ? "downloading" : heightReady ? "ready" : heightTiles ? "partial" : "pending";
  const progress = canopy.total > 0 ? canopy.done + "/" + canopy.total + " strips" : "checking";
  const stage = active ? [canopy.year, progress, canopy.state === "retrying" && "retrying"].filter(Boolean).join(" · ")
    : canopy.state === "complete" ? "ready" : canopy.state || "pending";
  return <details className="tree-source-status">
    <summary>
      <span data-warning={problem}>Canopy · {stage} · {years.length} {years.length === 1 ? "year" : "years"} saved</span>
      {active && <progress aria-label={"Canopy strips for " + canopy.year} max={canopy.total || 1}
        value={canopy.total ? canopy.done : undefined} />}
      <span>2020 heights · {height}</span>
    </summary>
    <div>
      <b>Mainland inputs</b> · Completed canopy years {years.join(", ") || "none yet"}.
      {" "}2020 laser survey · {heightTiles.toLocaleString("en-GB")} height tiles saved.
      {canopy.detail && <div data-warning={problem}>{canopy.detail}</div>}
      {problem && !active && <button type="button" disabled={busy || !token} onClick={resume}>Resume canopy download</button>}
      {error && <div role="alert" data-warning="true">{error}</div>}
      <div>Monthly NDVI updates independently. Choose <b>Recalculate map</b> and confirm to include new inputs in the saved score.</div>
    </div>
  </details>;
}
