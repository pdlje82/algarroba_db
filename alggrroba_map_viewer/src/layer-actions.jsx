import React from "react";
import { terms, hintTerms } from "./terms.jsx";
import { SeriesActivity } from "./import-panel.jsx";
import { otherBuild, seriesLabels, startLabel, wildfireBackgrounds } from "./ndvi-workflow.js";
import { SeriesWorkflow } from "./ndvi-workflow.jsx";

function layerAction(item, status, archive) {
  const { jobId, productId, ready } = status;
  if (jobId === "selected") {
    const current = archive.products?.includes(productId);
    if (archive.state === "review" || archive.state === "busy") return {};
    if (["starting", "running"].includes(archive.state)) {
      if (!current) return { note: "Another layer is importing. You can start this one when it finishes." };
      const progress = archive.totalWindows
        ? `${archive.checkedWindows.toLocaleString()} of ${archive.totalWindows.toLocaleString()} windows checked`
        : archive.activity?.label;
      return { note: progress };
    }
    if (ready && (item.kind === "static" || current && archive.state === "complete")) return {};
    const product = archive.productGroups.flatMap((group) => group.items).find((entry) => entry.id === productId);
    const note = product?.layers.length > 1 ? "Imports the full " + product.label + " package." : null;
    const label = current && archive.state === "failed" ? "Retry import"
      : current && archive.state === "paused" ? "Resume import" : ready ? "Check for updates" : "Import layer";
    return { label, note };
  }

  const job = archive.ndviSeries?.[jobId] ?? archive[jobId];
  if (!job || ["running", "starting", "busy", "review"].includes(job.state)) return {};
  if (jobId === "extraNdvi") return { label: "Resume screening" };
  if (!job.available) return { note: "Prepare the study area first." };
  if (jobId === "wildfires") return { label: ready ? "Update wildfire history" : "Start wildfire import" };
  if (jobId === "monthly" && !job.earthdata) return { note: "Open import status for Earthdata token setup." };
  return { label: startLabel(jobId, job) };
}

export function LayerActions({ imports, status, item, dismiss }) {
  const { status: archive, errors, startJob, pendingJob, openStatus, loadMaps, connectionError } = imports;
  const { jobId, productId } = status;
  if (connectionError) return <p className="import-notice" role="alert">{terms(connectionError)}</p>;
  if (!archive || !jobId) return null;

  const series = archive.ndviSeries?.[jobId];
  const pending = jobId === pendingJob;
  const waitFor = otherBuild(jobId, archive.ndviSeries, pendingJob);
  const { label, note } = layerAction(item, status, archive);
  const loadLabel = seriesLabels[jobId]?.load ?? (jobId === "wildfires" ? "Load wildfire maps" : "Load new maps");
  const load = () => loadMaps(jobId === "wildfires" ? wildfireBackgrounds : [item.id]);
  return <>
    {(item.regionalNdvi || item.regionalMoisture) && <p className="layer-action-note">The import controls below update the original Andarax archive.</p>}
    <div className="layer-job-actions">
      {status.loadable ? <button className="layer-primary" type="button" onClick={load}>{hintTerms(loadLabel)}</button>
        : label && <button className="layer-primary" type="button" disabled={Boolean(pendingJob || waitFor) || !archive.token}
          onClick={() => startJob(jobId, productId ? [productId] : undefined)}>{hintTerms(pending ? "Starting…" : label)}</button>}
      <button className="layer-open-import" type="button" onClick={() => {
        dismiss();
        openStatus(productId ?? jobId);
      }}>Open import status</button>
    </div>
    {!status.loadable && note && <p className="layer-action-note">{terms(note)}</p>}
    {errors[jobId] && <div className="import-notice" role="alert">{terms(errors[jobId])}</div>}
    {series && <SeriesWorkflow source={jobId} job={series} dismiss={dismiss} />}
    {series && <SeriesActivity job={series} source={jobId} pending={pending} />}
  </>;
}
