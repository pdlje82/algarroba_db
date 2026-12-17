import React, { useContext, useEffect, useRef, useState } from "react";
import { MapImports } from "./map-imports.jsx";
import { api, number, size } from "./eco.js";
import "./site-aerial.css";

const periods = { "1956": "1956–57 · Series B", current: "Recent · PNOA" };

function photoName(frame) {
  return [frame.label, frame.radius ? frame.radius + " m" : "ROI",
    frame.period === "1956" ? "1956–57" : "Recent"].join(" · ");
}

export function PhotoControls({ photo, change }) {
  return <div className="site-photo-controls">
    <strong>{photoName(photo.frame)}</strong>
    <button type="button" onClick={() => change(null)}>Hide photo</button>
    <label>Opacity
      <input type="range" min="0" max="100" value={photo.opacity} aria-label="Photo opacity"
        onChange={event => change({ ...photo, opacity: Number(event.target.value) })} />
      <output>{photo.opacity}%</output>
    </label>
  </div>;
}

// A menu can close during a download. Read the local inventory again when
// reopened. Only the Download button may request imagery from the provider.
function usePhotos(note, period, radius) {
  const { status } = useContext(MapImports);
  const token = status?.token;
  const body = note ? { id: note.id, period, ...(note.geometry.type === "Point" && { radius }) } : {};
  const key = JSON.stringify([body, note?.geometry]);
  const [response, setResponse] = useState({});
  const serial = useRef(0);
  const { info, error, pending } = response.key === key ? response : {};
  const plan = info?.plan;
  const check = note ? "plan" : "status";

  async function request(action) {
    const current = ++serial.current;
    const payload = action === "start" ? { ...body, asset: plan.asset } : action === "plan" ? body : {};
    setResponse({ key, info, pending: true });
    try {
      const result = await api("site-aerial-" + action, payload, token);
      if (current === serial.current) setResponse({ key, info: { plan, ...result } });
    } catch (reason) {
      if (current === serial.current) setResponse({ key, info, error: reason.message });
    }
  }

  useEffect(() => {
    if (token) request(check);
    return () => { serial.current++; };
  }, [key, token]);

  const running = info?.job?.state === "running";
  useEffect(() => {
    if (!running || pending || error || !token) return;
    const timer = setTimeout(() => request("status"), 1500);
    return () => clearTimeout(timer);
  }, [running, pending, error, token, key]);

  return { ...info, running, pending, error, token, retry: () => request(check), start: () => request("start") };
}

export function SiteAerial({ notes, site, setSite, show }) {
  const note = notes.find(item => item.id === site.id) ?? notes[0];
  const { period = "1956", radius = 500 } = site;
  const { plan, job, maps = [], running, pending, error, token, retry, start } = usePhotos(note, period, radius);
  const saved = maps.find(frame => frame.asset === plan?.asset);
  const failed = job?.state === "failed" && job.asset === plan?.asset;
  const point = note?.geometry.type === "Point";
  return <div className="site-aerial">
    {maps.length > 0 && <label>Saved on this PC
      <select value="" onChange={event => show(maps.find(frame => frame.asset === event.target.value))}>
        <option value="" disabled>Show a saved photo ({maps.length})</option>
        {maps.map(frame => <option key={frame.asset} value={frame.asset}>{photoName(frame)}
          {!frame.id && " · previous location"}</option>)}
      </select>
    </label>}
    {!note ? <p>Save a probe or draw a region first. You can then download just that site.</p> : <>
      <label>Location
        <select value={note.id} onChange={event => setSite({ ...site, id: event.target.value })}>
          {notes.map(item => <option key={item.id} value={item.id}>
            {item.geometry.type === "Point" ? "Probe" : "ROI"} · {item.properties.name}
          </option>)}
        </select>
      </label>
      <div className="site-photo-options">
        <label>Survey
          <select value={period} onChange={event => setSite({ ...site, period: event.target.value })}>
            {Object.entries(periods).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        {point && <label>Radius
          <select value={radius} onChange={event => setSite({ ...site, radius: Number(event.target.value) })}>
            {[250, 500, 1000, 2000].map(m => <option key={m} value={m}>{number(m)} m</option>)}
          </select>
        </label>}
      </div>
      <p>IGN / CNIG · {period === "1956" ? "American Series B." : "Recent aerial mosaic. Flight dates vary."}
        {" "}Save only {point ? "the circle around this probe" : "this region"}. The photo stays fixed.
        Probes read the map beneath it.</p>
    </>}
    <div role="status">
      {!token ? <p>Waiting for the local viewer connection…</p> : !job && !error ? <p>Checking saved photos…</p> : null}
      {running && <>
        <strong>{job.asset !== plan?.asset && "Another site photo · "}{job.stage}</strong>
        <progress aria-label="Aerial photo download" value={job.total ? job.done : undefined} max={job.total || 1} />
        {job.total > 0 && <p>{job.done} of {job.total} · Keep the viewer server open.</p>}
      </>}
      {plan?.blocked && <p className="site-photo-warning">{plan.blocked}</p>}
      {plan && !plan.blocked && <p>{number(plan.areaKm2, 3)} km² · {plan.resolution} m grid · {saved
        ? number(saved.coverage, 1) + "% covered" : "Allow " + size(plan.bytes) + " on disk"}</p>}
      {saved && <p>Saved on this PC. Missing survey areas stay transparent.</p>}
    </div>
    {failed && !saved && <p role="alert">{job.error || job.stage}</p>}
    {error && <p role="alert">{error}</p>}
    {error ? <button type="button" onClick={retry}>Check again</button>
      : saved ? <button type="button" onClick={() => show(saved)}>Show photo on map</button>
      : plan && !plan.blocked && !running && <button type="button" disabled={!token || pending} onClick={start}>
        {pending ? "Checking…" : failed ? "Retry photo download" : "Download site photo"}
      </button>}
  </div>;
}
