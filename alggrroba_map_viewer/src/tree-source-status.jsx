import React, { useEffect, useState } from "react";
import { api } from "./eco.js";
import { coveragePercent } from "./timeline.js";
import { terms } from "./terms.jsx";
import "./tree-source-status.css";

export function Height2014Status({source}) {
  if (!source) return null;
  const stage = source.state === "complete" ? "saved" : source.state === "idle" ? "not downloaded" : source.state;
  return <span data-warning={["failed", "paused", "partial"].includes(source.state)}>
    2014–15 mainland heights · {stage}{source.total > 0 && " · " + source.done + "/" + source.total + " tiles"}
    {Number.isFinite(source.coverage) && " · " + coveragePercent(source.coverage) + " usable area"}
  </span>;
}

export function HistoricalSourceStatus({status}) {
  if (!status) return null;
  const years = status.historyYears || [];
  const transfers = Object.entries(status.historySources || {});
  const score = status.sources?.find(item => item.id === "history");
  const problem = state => ["failed", "paused", "retrying"].includes(state);
  return <details className="tree-source-status">
    <summary>
      {score?.state === "outdated" && <span data-warning="true">Inputs changed</span>}
      <span>{years.length} {years.length === 1 ? "year" : "years"} with local inputs</span>
      {transfers.map(([id, source]) => <span key={id} data-warning={problem(source.state)}>
        {id.toUpperCase()} · {source.state} {source.total > 0 && source.done + "/" + source.total}
        {["running", "retrying"].includes(source.state) && <progress aria-label={id.toUpperCase() + " maps"}
          max={source.total || 1} value={source.total ? source.done : undefined} />}
      </span>)}
    </summary>
    <div>
      {score?.state === "outdated" && score.detail && <div data-warning="true">{score.detail}</div>}
      <b>Saved years</b> · {years.join(", ") || "none yet"}.
      {transfers.map(([id, source]) => source.detail &&
        <div key={id} data-warning={problem(source.state)}>{terms(id.toUpperCase() + " · " + source.detail)}</div>)}
      <div>Downloads run separately. Reload the archive to preview newly available years. Recalculate to use the latest inputs in the 30 m maps.</div>
    </div>
  </details>;
}

export function TreeSourceStatus({token, historical}) {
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
        setSources(historical ? status : status.treeSources || {});
        setUnavailable(false);
      } catch {
        if (!signal.aborted) setUnavailable(true);
      }
      if (!signal.aborted) timer = setTimeout(poll, 15000);
    }
    poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [historical]);

  if (unavailable) return <small className="eco-caution" role="status">Regional input status unavailable. Checking again shortly.</small>;
  if (historical) return <HistoricalSourceStatus status={sources} />;
  if (!sources?.canopy && !sources?.copernicusYears?.length) return null;
  const { canopy = {}, heightDownloading, heightReady, heightTiles = 0, height2014, copernicusYears } = sources;
  const years = [...(canopy.years || [])].sort();
  const active = ["running", "retrying"].includes(canopy.state);
  const problem = ["failed", "paused", "retrying"].includes(canopy.state);
  const height = heightDownloading ? "downloading" : heightReady ? "ready" : heightTiles ? "partial" : "pending";
  const progress = canopy.total > 0 ? canopy.done + "/" + canopy.total + " strips" : "checking";
  const stage = active ? [canopy.year, progress, canopy.state === "retrying" && "retrying"].filter(Boolean).join(" · ")
    : canopy.state === "complete" ? "ready" : canopy.state || "pending";
  return <details className="tree-source-status">
    <summary>
      {sources.scoreUpdate && <span data-warning="true">Check 10 m score</span>}
      <span data-warning={problem}>Su et al. · {stage} · {years.length} {years.length === 1 ? "year" : "years"} saved</span>
      {copernicusYears && <span>Copernicus · {copernicusYears.join(", ") || "no extra years saved"}</span>}
      {active && <progress aria-label={"Canopy strips for " + canopy.year} max={canopy.total || 1}
        value={canopy.total ? canopy.done : undefined} />}
      <span>2020 heights · {height}</span>
      <Height2014Status source={height2014} />
    </summary>
    <div>
      {sources.scoreUpdate && <div data-warning="true">{sources.scoreUpdate}</div>}
      <b>Mainland inputs</b> · Su et al. tree cover for {years.join(", ") || "no years yet"}.
      {" "}2020 laser survey · {heightTiles.toLocaleString("en-GB")} height tiles saved.
      {copernicusYears && <div>
        Copernicus Tree Cover Density can extend the 10 m series beyond the Iberian surveys.
        Choose <b>Prepare analysis → Canopy &amp; height surveys</b> with a Copernicus Data Space token.
        Load results to preview new years. Downloads for the historical 30 m model stay separate.
      </div>}
      {height2014 && <div>
        {height2014.detail} {height2014.state === "complete"
          ? "The 2014 score can use the saved mainland survey wherever a usable height exists."
          : "Use Preparation to download the optional 2014–15 mainland survey. The local survey remains available."}
      </div>}
      {canopy.detail && <div data-warning={problem}>{canopy.detail}</div>}
      {problem && !active && <button type="button" disabled={busy || !token} onClick={resume}>Resume canopy download</button>}
      {error && <div role="alert" data-warning="true">{error}</div>}
      <div>Each year needs tree cover or height. Monthly {terms("NDVI")} alone cannot add a year.
        Choose <b>Recalculate map</b>, confirm and load results to update the saved score.</div>
    </div>
  </details>;
}
