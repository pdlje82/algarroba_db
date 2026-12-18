import React, { useEffect } from "react";
import { monthlyId, pilots, scopedLayer } from "./eco.js";
import { groups } from "./gador.js";
import { GadorRecord, groupHints } from "./gador-overlays.jsx";
import { InspectorHeading } from "./layer-guide.jsx";
import { ReadingGuide } from "./reading-guide.jsx";
import { restorationColors } from "./restoration-map.js";
import { terms } from "./terms.jsx";
import { niceDate } from "./timeline.js";
import "./field-events.css";

const sources = {
  plantations: "MITECO · MFE50 forest inventory",
  projects: "Local planting reports and Junta de Andalucía",
  restoration: "Andalusian Parliament and local restoration reports",
};

const boundaryHints = {
  plantations:"Dashed outlines trace stands reconstructed from the forest inventory. The edge follows the mapped vegetation unit. The planting work could have covered only part of it.",
  projects:"A point identifies a reported site. Its symbol size gives no indication of the area planted. A record without a mapped location stays in the archive.",
  restoration:"The point locates the Sacromonte landmark. Dotted outlines reconstruct overlap with fire perimeters. The exact boundary of work on the ground remains unknown.",
};

export function gadorLayers(model) {
  return Object.entries(groups).map(([group, title]) => ({
    id: "gador-" + group, title, gadorGroup: group, note: groupHints[group], source: sources[group],
    aliases: "Sierra de Gádor", enabled: model.settings[group], toggle: () => model.change({ [group]: !model.settings[group] }),
  }));
}

function Link({ id, inspectLayer, children }) {
  return <button type="button" className="field-link" onClick={() => inspectLayer(id)}>
    {children} <span aria-hidden="true">→</span>
  </button>;
}

function RecordList({ records, model }) {
  const groups = [
    ["In selected municipalities", records.filter(r => r.geometry)],
    ["Outside the selection", records.filter(r => r.outside)],
    ["Archive only · no mapped location", records.filter(r => !r.geometry && !r.outside)],
  ].filter(([, entries]) => entries.length);
  const selected = records.find(r => r.properties.id === model.selection?.id)
    ?? groups[0]?.[1].find(r => !model.settings.follow || r.properties.start <= model.day)
    ?? groups[0]?.[1][0];
  if (!selected) return <p>No records available.</p>;
  return <>
    <label>Restoration records
      <select value={selected.properties.id} onChange={event => model.select({id:event.target.value})}>
        {groups.map(([label, entries]) => <optgroup key={label} label={label}>
          {entries.map(({properties:p}) => <option key={p.id} value={p.id}>
            {p.name} · {p.start.slice(0, 4)}{p.evidence === "record" ? " · archive only" : ""}
          </option>)}
        </optgroup>)}
      </select>
    </label>
    <GadorRecord key={selected.properties.id} item={selected} model={model} />
  </>;
}

export function GadorInspector({ item, model, field, onClose, starred, onStar, inspectLayer, pinned, togglePin, moveHandle }) {
  const { settings, change, setOpen } = model;
  // Browsing loads the clipped catalogue without enabling an overlay or moving the map.
  useEffect(() => {
    setOpen(true);
    return () => setOpen(false);
  }, [setOpen]);
  const group = item.gadorGroup;
  const records = model.records.filter(r => r.properties.group === group);
  const mapped = records.filter(r => r.geometry);
  const unmapped = records.filter(r => !r.geometry && !r.outside).length;
  const later = settings.follow ? mapped.filter(r => !model.day || r.properties.start > model.day).length : 0;
  const shown = item.enabled ? mapped.length - later : 0;
  const status = model.error ? {tone:"failed", label:"Unavailable"} :
    model.loading ? {tone:"running", label:"Loading"} :
    !item.enabled ? {tone:"muted", label:"Hidden"} :
    shown ? {tone:"ready", label:shown + " shown"} :
    {tone:"muted", label:later ? "Later dates" : "Outside selection"};
  return <div className="field-detail">
    <InspectorHeading {...{field, onClose, starred, onStar, status, pinned, togglePin, moveHandle}} title={item.title}
      kind="Sierra de Gádor · Overlay" active={shown > 0}>{item.note}</InspectorHeading>
    <section className="field-block field-gador">
      <h3>Map display</h3>
      <label className="event-toggle">Show overlay
        <input type="checkbox" role="switch" checked={item.enabled} onChange={item.toggle} />
      </label>
      <label className="event-toggle">Follow map date
        <input type="checkbox" role="switch" checked={settings.follow}
          onChange={e => change({follow:e.target.checked})} />
      </label>
      <p className="event-meta">All three Gádor overlays · {settings.follow
        ? model.day ? "Through " + niceDate(model.day) : "Waiting for map date" : "All dates"}</p>
      {model.loading ? <p role="status">Reading local boundaries…</p> : model.error ?
        <p role="alert">Cannot read local overlays. <button type="button" onClick={model.retry}>Retry</button></p> : <>
        <p>{mapped.length} mapped here · {unmapped} archive only
          {records.length > mapped.length + unmapped && " · " + (records.length - mapped.length - unmapped) + " outside selection"}</p>
        {later > 0 && <p>{later} later than the map date.{" "}
          <button type="button" className="field-link" onClick={() => change({follow:false})}>Show all dates</button></p>}
      </>}
      <div className="event-symbols" style={{"--symbol-color":restorationColors[group]}}>
        {group === "plantations" ? <span><i className="map-symbol" data-shape="dashed" />Reconstructed stands</span> :
          <span><i className="map-symbol" data-shape="point" />{group === "projects" ? "Documented site" : "Sacromonte landmark"}</span>}
        {group === "restoration" && <span><i className="map-symbol" data-shape="dotted" />Reconstructed fire overlap</span>}
      </div>
      <ReadingGuide title="these records" sections={[
        ["Location evidence",boundaryHints[group]],
        ["Check the date","Follow map date filters records by their start date. A symbol can remain long after work finished. Compare aerial photos from before and after the record to check what changed."],
      ]}/>
      {!records.some(r => r.properties.evidence === "documented") &&
        <p className="field-note warning">No verified project boundaries are available for this layer.</p>}
    </section>
    {!model.loading && !model.error && <section className="field-block field-gador">
      <h3>Sierra de Gádor</h3>
      <RecordList records={records} model={model} />
    </section>}
    <section className="field-block field-event-links">
      <h3>Related layers</h3>
      {Object.entries(groups).map(([id, title]) => id !== group &&
        <Link key={id} id={"gador-" + id} inspectLayer={inspectLayer}>{title}</Link>)}
      <Link id="wildfires" inspectLayer={inspectLayer}>Wildfire perimeters</Link>
    </section>
  </div>;
}

function fireDate(info) {
  const day = info.start || info.visibleFrom || "";
  return info.datePrecision === "year" ? day.slice(0, 4) :
    info.datePrecision === "month" ? day.slice(0, 7) : day;
}

function StudyControls({ event, fire, manifest, items, zoom, selectEvent, compareFire, chooseLayer, regionalPreparation }) {
  const { id, properties:info } = event;
  const point = event.geometry.type === "Point";
  const study = manifest.eco?.fires?.[id];
  const analysis = fire.analysis[id];
  const pair = analysis?.comparison || (fire.selected?.id === id && fire.comparison?.options?.length);
  const original = fire.allFeatures.find(f => f.id === id)?.properties;
  const partial = analysis?.areaHa != null && analysis.areaHa + .05 < original?.studyAreaHa;
  const regional = !point && manifest.regional && regionalPreparation;
  const recovery = study?.series?.some(row => Number.isFinite(row.recovery));
  const structure = ["Canopy", "Height"].find(metric =>
    study?.series?.some(row => Number.isFinite(row[metric.toLowerCase()])));
  const matched = study?.matchedCells > 0 && study?.controlCells > 0;
  const controls = scopedLayer(items.get("eco-controls"), id)?.frames?.length;
  return <>
    <p className="event-meta">{point ? "Reported location" : study?.pilot ? "Detailed pilot" : "Fire perimeter"}
      {info.studyAreaHa != null && " · " + info.studyAreaHa.toLocaleString("en-GB", {maximumFractionDigits:2}) + " ha in selection"}</p>
    <p className="event-meta">{info.status && terms(info.status)}{info.status && info.source && " · "}
      {info.sourceUrl?.startsWith("https://")
        ? <a href={info.sourceUrl} target="_blank" rel="noreferrer">{info.source} ↗</a>
        : info.source}</p>
    <div className="event-actions">
      <button type="button" onClick={() => zoom(event)}>Zoom to fire</button>
      <button type="button" onClick={() => selectEvent(id)}>Overview</button>
    </div>
    {pair && <button className="field-link" type="button" onClick={compareFire}>Before / after</button>}
    {regional && info.start && (!pair || partial && !analysis?.regional) &&
      <button type="button" onClick={() => regionalPreparation(id)}>{pair ? "Prepare regional pair" : "Prepare pair"}</button>}
    {point ? <p className="field-note">No mapped perimeter. A reported location cannot define the burned area.</p> :
      !pair && !info.start ? <p className="field-note">A dated perimeter is required for a before and after comparison.</p> :
      !pair && !regional && <p className="field-note">Browse fires to check the available image pairs.</p>}
    {partial && <p className="field-note warning">The saved study covers {analysis.areaHa.toLocaleString("en-GB")} ha
      ({(100 * analysis.areaHa / original.studyAreaHa).toFixed(1)}% of the regional footprint).
      Original comparisons use that smaller area.</p>}
    {study ? <>
      <p>{matched ? "Matched unburned reference cells within 2 km stay fixed when the selection changes." :
        "The saved history uses this fire’s own seasonal baseline without matched unburned cells."}
        {id === pilots[1] && " Both height surveys follow the 2014 fire."}
        {id === pilots[0] && " Compare 2018 canopy with 2020–21 structure."}</p>
      <div className="event-actions">
        <button type="button" disabled={!recovery} onClick={() => selectEvent(id, "Recovery")}>Recovery chart</button>
        <button type="button" disabled={!controls} onClick={() => chooseLayer("eco-controls")}>Reference cells</button>
      </div>
      {!recovery && <p className="event-meta">No recovery series for this study.</p>}
      <button type="button" className="field-link" disabled={!structure}
        title={structure ? undefined : "No canopy or height observations for this study"} onClick={() => selectEvent(id, structure)}>Vegetation structure</button>
    </> : !point && <p>Overview uses available rainfall and monthly observations. This perimeter has no matched recovery study.</p>}
    {regional && <button type="button" onClick={() => regionalPreparation(id, "structure")}>Prepare height and canopy</button>}
  </>;
}

export function FireStudy({ fire, eventId, selectEvent, zoom, compareFire, regionalPreparation, manifest,
  chooseLayer, items, inspectLayer, day }) {
  const event = fire.features.find(f => f.id === eventId);
  const links = [
    ["eco-recovery", "Greenness recovery"], [monthlyId, "Monthly greenness"],
    ["eco-rain", "Monthly rainfall"], ["eco-rain-anomaly", "Rainfall anomaly"],
    ["eco-canopy", "Tree cover"], ["eco-height", "Vegetation height"],
  ].filter(([id]) => items.has(id));
  return <>
    <section className="field-block field-fire eco-fire-select">
      <h3>Recovery evidence</h3>
      <p className="event-meta">Fires follow the map date{day && " · Through " + niceDate(day)}</p>
      {fire.error && <p role="alert">{fire.error} <button type="button" onClick={fire.reload}>Retry catalogue</button></p>}
      {fire.features.length ? <label>Fire study
        <select aria-label="Fire study" value={event?.id ?? ""} onChange={e => selectEvent(e.target.value)}>
          {!event && <option disabled value="">Choose a wildfire</option>}
          {fire.features.slice().reverse().map(({id,properties}) => <option key={id} value={id}>
            {fireDate(properties)} · {properties.name}
          </option>)}
        </select>
      </label> : !fire.error && <p>{fire.available ? "No fires in this selection." : "Prepare the wildfire catalogue in Map import."}</p>}
      {event && <StudyControls {...{event,fire,manifest,items,zoom,selectEvent,compareFire,chooseLayer,regionalPreparation}} />}
    </section>
    <section className="field-block field-event-links">
      <h3>Sierra de Gádor</h3>
      <div className="field-note warning"><strong>Reconstructed extent</strong>
        <p>The Terque outline shows where the burn intersects three public forests. The Sacromonte point marks a hill. Treatment boundaries remain unknown.</p>
      </div>
      <Link id="gador-restoration" inspectLayer={inspectLayer}>Post-fire restoration</Link>
      {links.length > 0 && <h3>Related layers</h3>}
      {links.map(([id,title]) => <Link key={id} id={id} inspectLayer={inspectLayer}>{title}</Link>)}
    </section>
  </>;
}
