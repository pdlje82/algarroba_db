import React, { useEffect, useMemo, useRef, useState } from "react";
import { area } from "@turf/area";
import { intersect } from "@turf/intersect";
import { niceDate } from "./timeline.js";
import { terms, hintTerms } from "./terms.jsx";
import { firesCrossed, wildfireDay, wildfireWindowStart } from "./wildfire-timeline.js";
import { useWildfireLabels } from "./use-wildfire-labels.js";

const emptyFeatures = [];
const figure = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
const month = new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
const hectares = (number) => number == null ? "Unavailable" : figure.format(number) + " ha";
const change = new Intl.NumberFormat(undefined, { maximumFractionDigits: 3, signDisplay: "exceptZero" });
const geoTiff = (frame) => "/api/archives/andarax/values/wildfire-ndvi/" + frame.asset;

function fireDate(fire) {
  if (fire.datePrecision === "year") return fire.visibleFrom.slice(0, 4);
  if (fire.datePrecision === "month") return month.format(new Date(fire.visibleFrom + "T00:00:00Z"));
  return niceDate(fire.start || fire.visibleFrom);
}

function fireMarker(feature) {
  const fire = feature.properties;
  const area = fire.studyAreaHa == null ? "Reported location" : hectares(fire.studyAreaHa) + " in Andarax";
  return { feature, summary: fireDate(fire) + " · " + area };
}

export function useWildfires(configuration, years, initiallyEnabled = true) {
  const [payload, setPayload] = useState(null);
  const [enabled, setEnabled] = useState(Boolean(configuration?.available && initiallyEnabled));
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const [selectedId, setSelectedId] = useState("");
  const [optionIndex, setOptionIndex] = useState(0);
  const [notices, setNotices] = useState([]);
  const [held, hold] = useState(null);
  const labels = useWildfireLabels(configuration?.available);
  const [retry, setRetry] = useState(0);
  const previous = useRef("");
  const features = payload?.features ?? emptyFeatures;
  const selected = useMemo(() => features.find((feature) => feature.id === selectedId), [features, selectedId]);
  const comparison = payload?.comparisons?.[selectedId] ?? null;
  const markers = useMemo(() => {
    if (!enabled) return [];
    if (!open || !selected || notices.some(({ feature }) => feature.id === selected.id)) return notices;
    return [...notices, fireMarker(selected)];
  }, [enabled, open, selected, notices]);

  useEffect(() => {
    if (!configuration?.available) return;
    const controller = new AbortController();
    fetch("/api/archives/andarax/wildfires", { signal: controller.signal }).then((response) => {
      if (!response.ok) throw new Error("Cannot read the local wildfire catalogue.");
      return response.json();
    }).then((data) => {
      if (!controller.signal.aborted) {
        setPayload(data);
        setError("");
      }
    }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [configuration, retry]);

  useEffect(() => {
    // Hold a timed label during a drag, without extending other notices or
    // carrying any of them backwards across a rewind or loop.
    const expiring = notices.filter(notice => notice.feature.id !== held);
    if (!expiring.length) return;
    const remaining = Math.min(...expiring.map((notice) => notice.until)) - performance.now();
    const timer = setTimeout(() => {
      setNotices((active) => active.filter(({ until, feature }) => feature.id === held || until > performance.now()));
    }, Math.max(0, Math.min(remaining + 1, 2_147_483_647)));
    return () => clearTimeout(timer);
  }, [notices, held]);

  function advance(entry, playing) {
    const current = wildfireDay(entry);
    const crossed = playing && enabled ? firesCrossed(features, previous.current, current,
      wildfireWindowStart(entry), years) : [];
    const rewound = current < previous.current;
    previous.current = current;
    if (!crossed.length && !rewound) return;
    const until = performance.now() + 1000 * (configuration?.noticeSeconds ?? 4);
    setNotices((active) => {
      // A timer from the previous pass must never follow the playhead into a new loop.
      const byId = new Map(rewound ? [] : active.map((notice) => [notice.feature.id, notice]));
      for (const feature of crossed) {
        byId.set(feature.id, { ...fireMarker(feature), until });
      }
      return [...byId.values()];
    });
  }

  return { available: configuration?.available, features, coverage: payload?.coverage, enabled, error, open, selected,
    notices, markers, comparison, optionIndex, labels, hold,
    advance, clear() { previous.current = ""; setNotices((active) => active.length ? [] : active); },
    toggle(checked) { setEnabled(checked); if (!checked) setNotices([]); },
    browse() { setOpen(true); setEnabled(true); },
    close() { setOpen(false); },
    select(id) { setSelectedId(id); setOptionIndex(0); setEnabled(true); setOpen(true); },
    selectOption(index) { setOptionIndex(index); },
    reload() { setRetry((value) => value + 1); },
  };
}

export function WildfireToggle({ fire }) {
  return <section className="wildfire-toggle" aria-label="Wildfire overlay">
    <label title="REDIAM and Copernicus fire perimeters clipped to Andarax. Shows when and where a fire was documented. Use the paired NDVI maps to compare greenness before and after the event.">
      <input type="checkbox" checked={fire.enabled} disabled={!fire.available} onChange={(event) => fire.toggle(event.target.checked)} />
      Wildfires
    </label>
    <button disabled={!fire.available} onClick={fire.browse}>Browse fires</button>
    {!fire.available && <span>Prepare in Map import</span>}
    {fire.error && <button onClick={fire.reload}>Retry catalogue</button>}
  </section>;
}

function RoiOverlap({ feature, rois }) {
  const [roi, setRoi] = useState("");
  const chosen = rois.find((item) => item.id === roi);
  const overlap = useMemo(() => {
    if (!chosen || feature.geometry.type === "Point") return null;
    const polygon = intersect({ type: "FeatureCollection", features: [feature, chosen] });
    const overlapArea = polygon ? area(polygon) : 0;
    return { hectares: overlapArea / 10_000, percent: area(chosen) ? 100 * overlapArea / area(chosen) : 0 };
  }, [chosen, feature]);
  if (!rois.length || feature.geometry.type === "Point") return null;
  return <div className="wildfire-roi">
    <label>Saved region of interest
      <select value={chosen?.id ?? ""} onChange={(event) => setRoi(event.target.value)}>
        <option value="">Choose an ROI</option>
        {rois.map((item) => <option value={item.id} key={item.id}>{item.properties.name}</option>)}
      </select>
    </label>
    {overlap && <p>{hectares(overlap.hectares)} overlap · {figure.format(overlap.percent)}% of the selected ROI</p>}
  </div>;
}

export function WildfirePanel({ fire, rois, locate, mode, day, setMode, close, select, selectOption }) {
  if (!fire.open) return null;
  const feature = fire.selected;
  const info = feature?.properties;
  const option = fire.comparison?.options[fire.optionIndex];
  const years = Object.entries(fire.coverage?.rediamYears || {});
  const missingYears = years.filter(([, state]) => state === "unavailable").map(([year]) => year);
  return <aside className="wildfire-panel" aria-label="Wildfire details">
    <div className="wildfire-panel-header">
      <h3>Wildfires</h3>
      <button onClick={close} aria-label="Close wildfire details">Close</button>
    </div>
    <div className="wildfire-position-controls">
      <span>Drag a label to move it. Positions are saved separately in 2D and 3D.</span>
      <button type="button" disabled={!fire.labels.positions.length}
        title="Restore automatic placement for every wildfire label in 2D and 3D"
        onClick={() => fire.labels.change({ action: "reset" })}>Reset positions</button>
    </div>
    <label>Event
      <select aria-label="Wildfire event" value={feature?.id ?? ""} onChange={(event) => select(event.target.value)}>
        <option value="">Choose a wildfire</option>
        {fire.features.slice().reverse().map(({ id, properties }) => <option key={id} value={id}>
          {fireDate(properties)} · {properties.name}
        </option>)}
      </select>
    </label>
    {info && <>
      <h4>{info.name}</h4>
      <p className="wildfire-status">{terms(info.status)}</p>
      {!mode && day && (info.start || info.visibleFrom) > day &&
        <p>This fire is hidden on the map until {fireDate(info)}.</p>}
      <dl>
        <dt>{info.datePrecision === "satellite date" ? "Satellite detection" : info.datePrecision === "day" ? "Start" : "Report period"}</dt><dd>{fireDate(info)}</dd>
        {info.end && <><dt>{info.datePrecision === "satellite date" ? "Latest detection" : "End"}</dt><dd>{info.endSourceUrl
          ? <a href={info.endSourceUrl} target="_blank" rel="noreferrer">{niceDate(info.end)} ↗</a> : niceDate(info.end)}</dd></>}
        {info.mapped && <><dt>Mapped on</dt><dd>{niceDate(info.mapped)}</dd></>}
        <dt>Playback outline from</dt><dd>{niceDate(info.visibleFrom)}</dd>
        {info.sourceRecordId && <><dt>Source record</dt><dd>{terms(info.sourceRecordId)}</dd></>}
        {info.providerAreaHa != null && <><dt>Provider area</dt><dd>{hectares(info.providerAreaHa)}</dd></>}
        {info.mappedAreaHa != null && <><dt>Full mapped footprint</dt><dd>{hectares(info.mappedAreaHa)}</dd></>}
        {info.studyAreaHa != null && <><dt>Mapped within Andarax</dt><dd>{hectares(info.studyAreaHa)}</dd></>}
      </dl>
      <p><a href={info.sourceUrl} target="_blank" rel="noreferrer">{hintTerms(info.source)} ↗</a>
        {info.relatedSourceUrl && <> · <a href={info.relatedSourceUrl} target="_blank" rel="noreferrer">Annual fire report ↗</a></>}</p>
      <button onClick={() => locate(feature)}>{feature.geometry.type === "Point" ? "Zoom to location" : "Zoom to perimeter"}</button>
      <RoiOverlap feature={feature} rois={rois} />
      {option ? <section className="wildfire-comparison-controls" aria-label="Wildfire NDVI comparison">
        <h4>Greenness before and after the fire</h4>
        <label>Comparison
          <select aria-label="Wildfire comparison date" value={fire.optionIndex} onChange={(event) => selectOption(Number(event.target.value))}>
            {fire.comparison.options.map((item, index) => <option key={item.id} value={index}>{item.label} · {niceDate(item.frames.after.captured)}</option>)}
          </select>
        </label>
        <p>{terms(option.source)} · 30 m<br />{niceDate(option.frames.before.captured)} → {niceDate(option.frames.after.captured)}</p>
        <p>{figure.format(option.beforePercent)}% clear before · {figure.format(option.afterPercent)}% clear after<br />
          {figure.format(option.pairedPercent)}% clear on both dates · mean {terms("ΔNDVI")} {change.format(option.meanChange)}</p>
        <details className="wildfire-acquisitions">
          <summary>Source acquisitions</summary>
          {[option.frames.before, option.frames.after].map((frame) => <div key={frame.asset}>
            <strong>{frame.label} · {niceDate(frame.captured)}</strong>
            <ul>{(frame.acquisitions[0].sourceIds ?? [frame.acquisitions[0].id]).map((id, index) => <li key={id}>
              {terms(id)}{frame.acquisitions[0].sourceTimestamps?.[index] && <small>{frame.acquisitions[0].sourceTimestamps[index]}</small>}
            </li>)}</ul>
          </div>)}
        </details>
        <div className="wildfire-actions">
          <button aria-pressed={mode === "pair"} onClick={() => setMode(mode === "pair" ? null : "pair")}>Before / after</button>
          <button aria-pressed={mode === "change"} onClick={() => setMode(mode === "change" ? null : "change")}>{hintTerms("NDVI change")}</button>
        </div>
        {mode && <p className="wildfire-downloads">
          {mode === "pair" ? <>
            <a href={geoTiff(option.frames.before)} download>Before GeoTIFF</a>{" · "}
            <a href={geoTiff(option.frames.after)} download>After GeoTIFF</a>
          </> : <a href={geoTiff(option.frames.change)} download>Change GeoTIFF</a>}
        </p>}
      </section> : <p>{terms(fire.comparison?.reason || "No paired NDVI maps are available for this event.")}</p>}
    </>}
    <details className="wildfire-coverage">
      <summary>Source coverage</summary>
      <p>{terms("REDIAM publishes Andalusian perimeters above 10 ha. Copernicus EMS and EFFIS supply additional mapped events. EFFIS outlines are provisional.")}</p>
      {years.length > 0 && <p>{terms("REDIAM")} years available {years.length - missingYears.length} of 18 (2008–2025).
        {missingYears.length > 0 && " Unavailable years " + missingYears.join(", ") + "."}</p>}
      {fire.coverage?.effis === "cached" && <p>The last saved {terms("EFFIS")} results are shown.</p>}
      {fire.coverage?.effis === "unavailable" && <p>{terms("EFFIS")} was unavailable during the last update.</p>}
    </details>
  </aside>;
}

export function WildfireMapLabel({ frame, mode }) {
  if (!frame) return null;
  return <>
    <span className="map-date-label">{mode === "change" ? "Observed greenness change" : frame.label + " the fire"}</span>
    <strong>{mode === "change"
      ? frame.acquisitions.map(({ datetime }) => niceDate(datetime.slice(0, 10))).join(" → ")
      : niceDate(frame.captured)}</strong>
    <div className="capture-note">{terms(frame.dataSource)} · {figure.format(frame.coverage)}% clear{mode === "change" ? " on both dates" : ""}</div>
    {mode === "change" && <div className="wildfire-key"><span>−0.6 · decline</span><i /><span>+0.6 · increase</span></div>}
  </>;
}
