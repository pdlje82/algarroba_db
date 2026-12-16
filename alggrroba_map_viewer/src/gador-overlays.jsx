import React, { useEffect, useMemo, useState } from "react";
import { restorationColors } from "./restoration-map.js";
import { eligibleRecords, evidence, groups, restorationView, overlaySettings, through } from "./gador.js";
import "./gador-overlays.css";

const empty = [];
const area = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });
export const groupHints = {
  plantations: "Dashed outlines reconstruct stands from the 2001–02 forest inventory. Planting years are unknown.",
  projects: "Dots mark documented planting locations. Records without coordinates stay in the catalogue.",
  restoration: "Gold marks the Sacromonte landmark and the overlap of the Terque fire with named public forests.",
};

function usePane(map, records, eligible, day, follow, focus) {
  const count = through(eligible, day, follow);
  // A new playback frame almost never changes the set of records shown.
  const data = useMemo(() => restorationView(records, eligible, count, focus), [records, eligible, count, focus]);
  useEffect(() => { map?.setRestoration(data); }, [map, data]);
  return count;
}

export function useGador({ boundary, initial, mainMap, leftMap, day, referenceDay }) {
  const [settings, configure] = useState(() => overlaySettings(initial));
  const [open, setOpen] = useState(false);
  const [selection, select] = useState(null);
  const [catalogue, setCatalogue] = useState(null);
  const [retry, setRetry] = useState(0);
  const active = Object.keys(groups).some(group => settings[group]);
  const needsData = Boolean(boundary && (open || active) && catalogue?.boundary !== boundary);
  useEffect(() => {
    if (!needsData) return;
    const worker = new Worker(new URL("./gador-worker.js", import.meta.url), { type: "module" });
    worker.onmessage = ({ data }) => setCatalogue({ boundary, ...data });
    worker.onerror = () => setCatalogue({ boundary, error: true });
    worker.postMessage(boundary);
    return () => worker.terminate();
  }, [needsData, boundary, retry]);
  const records = catalogue?.boundary === boundary ? catalogue?.records ?? empty : empty;
  const eligible = useMemo(() => eligibleRecords(records, settings), [records, settings]);
  const focus = open ? selection?.id : null;
  const shown = usePane(mainMap, records, eligible, day, settings.follow, focus);
  usePane(leftMap, records, eligible, referenceDay, settings.follow, focus);
  const change = React.useCallback(patch => configure(current => ({ ...current, ...patch })), []);
  function pick(id) {
    setOpen(true);
    select({ id, fromMap: true });
  }
  return {
    active, settings, change, open, setOpen, records, shown, eligible, day,
    select, selection, pick, loading: needsData, error: catalogue?.error,
    retry() { setCatalogue(null); setRetry(n => n + 1); },
    locate(record) {
      change({ [record.properties.group]: true, ...((!day || record.properties.start > day) && { follow: false }) });
      select({ id: record.properties.id });
      mainMap?.locateFeature(record);
    },
  };
}

export function GadorRecord({ item, model }) {
  const p = item.properties;
  const later = model.settings.follow && (!model.day || p.start > model.day);
  const kind = p.evidence;
  const sources = [[p.source, p.url], [p.secondarySource, p.secondaryUrl], [p.mapSource, p.mapUrl],
    [p.fireSource, p.fireUrl], [p.reportSource, p.reportUrl]];
  const areaLabel = kind === "context" ? "Fire overlap" : kind === "reconstructed" ? "Inventory area" :
    p.status === "Contract awarded" ? "Contract target" : "Reported area";
  const canZoom = Boolean(item.geometry);
  return <article className="gador-record" style={{ "--gador": restorationColors[p.group] }}>
    <strong>{evidence[kind]}</strong>
    <div>{p.period}</div>
    {p.status && <div>{p.status}</div>}
    {p.areaHa != null && <div>{areaLabel} · {area.format(p.areaHa)} ha</div>}
    {p.species && <div className="gador-species">{p.species}</div>}
    <p>{p.detail}</p>
    {canZoom ? <button type="button" onClick={() => model.locate(item)}>
      {later ? "Show all dates and zoom" : "Show on map and zoom"}</button> :
      <p className="gador-muted">{item.outside ? "Outside the selected municipalities." :
        "Archive record only. No confirmed position or perimeter."}</p>}
    <details>
      <summary>Sources and boundaries</summary>
      {p.method && <p>{p.method}</p>}
      {kind === "reconstructed" && <p>The inventory uses a scale of 1:50,000. The outlines stop at the edge of the Sierras de Gádor y Enix protected area.</p>}
      {kind === "location" && <p>The point locates the site or a nearby landmark. No area is inferred from it.</p>}
      {kind === "context" && <p>The dotted outline shows geographical context only. It cannot be used to measure treated land.</p>}
      {canZoom && kind !== "location" && <p>Outlines stop at selected municipalities. Areas refer to the full record.</p>}
      {sources.filter(([, url]) => url?.startsWith("https://")).map(([source, url]) =>
        <a key={url} href={url} target="_blank" rel="noreferrer">{source} ↗</a>)}
    </details>
  </article>;
}
