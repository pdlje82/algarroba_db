import React, { useEffect, useMemo, useRef, useState } from "react";
import { restorationColors } from "./restoration-map.js";
import { eligibleRecords, evidence, groups, restorationView, overlaySettings, through } from "./gador.js";
import "./gador-overlays.css";

const empty = [];
const area = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });
const groupHints = {
  plantations: "Dashed outlines reconstruct stands from the 2001–02 forest inventory. Planting years are unknown.",
  projects: "Dots mark documented planting locations. Records without coordinates stay in the catalogue.",
  restoration: "Gold marks the Sacromonte landmark and the overlap of the Terque fire with named public forests.",
};
const icons = { plantations: "dashed", projects: "point", restoration: "dotted" };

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
  function change(patch) { configure(current => ({ ...current, ...patch })); }
  function pick(id) {
    setOpen(true);
    select({ id, fromMap: true });
  }
  return {
    active, settings, change, open, setOpen, records, shown, eligible, day,
    select, selection, pick, loading: needsData, error: catalogue?.error,
    retry() { setCatalogue(null); setRetry(n => n + 1); },
    locate(record) {
      change({ [record.properties.group]: true, ...(record.properties.start > day && { follow: false }) });
      select({ id: record.properties.id });
      mainMap?.locateFeature(record);
    },
  };
}

function Record({ item, model }) {
  const p = item.properties;
  const later = model.settings.follow && p.start > model.day;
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

export function GadorOverlays({ model }) {
  const { active, settings, change, records, selection, open, setOpen, eligible, shown } = model;
  const details = useRef(null);
  const current = records.find(r => r.properties.id === selection?.id) ?? eligible[0] ?? records[0];
  const later = eligible.length - shown;
  useEffect(() => {
    if (!selection?.fromMap || !details.current) return;
    const overlays = details.current.closest(".eco-overlays");
    if (overlays) overlays.open = true;
    details.current.scrollIntoView({ block: "nearest" });
  }, [selection]);
  return <section className="gador" aria-label="Sierra de Gádor restoration">
    <header>
      <b>Sierra de Gádor</b>
      <button type="button" aria-label="Browse restoration records" aria-expanded={open}
        onClick={() => setOpen(!open)}>{open ? "Close" : "Browse"}</button>
    </header>
    {Object.entries(groups).map(([group, label]) => <label key={group} className="gador-line"
      title={groupHints[group]} style={{ "--symbol-color": restorationColors[group] }}>
      <input type="checkbox" checked={settings[group]}
        onChange={event => change({ [group]: event.target.checked })} />
      {label}<span aria-hidden="true" className="map-symbol" data-shape={icons[group]}/>
    </label>)}
    {(active || open) && <>
      <div className="gador-timing">
        <label><input type="checkbox" checked={settings.follow}
          onChange={event => change({ follow: event.target.checked })} />Follow map date</label>
        <span>{settings.follow ? model.day?.slice(0, 4) || "…" : "All dates"}</span>
      </div>
      {model.loading ? <small role="status">Reading local boundaries…</small> : model.error ?
        <small role="alert">Cannot read local overlays. <button type="button" onClick={model.retry}>Retry</button></small> :
        active && (eligible.length === 0 ? <small>No mapped sites in this selection.</small> : later > 0 ?
          <small>{shown} shown · {later} later <button type="button" onClick={() => change({ follow: false })}>Show all dates</button></small> :
          <small>{shown} {shown === 1 ? "record" : "records"} on map</small>)}
      {active && <div className="gador-key">
        {settings.plantations && <span>Dashed · reconstructed stands, 2001–02</span>}
        {settings.projects && <span>Violet dots · documented sites only</span>}
        {settings.restoration && <span>Gold · hill and reconstructed fire overlap</span>}
      </div>}
    </>}
    {open && current && <div ref={details} className="gador-browser">
      <label>Restoration records
        <select value={current.properties.id} onChange={e => model.select({ id: e.target.value })}>
          {Object.entries(groups).map(([group, name]) =>
            <optgroup key={group} label={name}>
              {records.filter(r => r.properties.group === group).map(({ properties: p }) =>
                <option key={p.id} value={p.id}>{p.name} · {p.start.slice(0, 4)}{p.evidence === "record" ? " · archive only" : ""}</option>)}
            </optgroup>)}
        </select>
      </label>
      <Record key={current.properties.id} item={current} model={model} />
      <small>Solid lines are reserved for verified project boundaries. None are available in this edition.</small>
    </div>}
  </section>;
}
