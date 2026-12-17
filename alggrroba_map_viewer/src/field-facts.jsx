import React from "react";
import { coveragePercent } from "./timeline.js";
import { statusDate, statusRange } from "./map-history.jsx";
import { historicalTreeEvidence, inputColors, readModel, treeCoverage } from "./calculated-layers.js";
import { modelWeights, monthlyId, number } from "./eco.js";
import { hintTerms, terms } from "./terms.jsx";

function Measure({ value, label, colour }) {
  return <>
    <div className="field-measure"><strong>{coveragePercent(value)}</strong><span>{label}</span></div>
    <div aria-hidden="true" className="field-bar"><span style={{ width: value + "%", background: colour }}/></div>
  </>;
}

function GeographicCoverage({ municipalities }) {
  if (!municipalities?.length) return null;
  const total = municipalities.reduce((n, m) => n + m.area, 0);
  const original = municipalities.reduce((n, m) => n + Math.min(m.area, m.overlap), 0);
  if (!(total > 0) || !Number.isFinite(original)) return null;
  const inside = municipalities.filter(m => m.overlap >= m.area).length;
  const outside = municipalities.filter(m => !m.overlap).length;
  const count = municipalities.length;
  return <section className="field-block">
    <h3>Geographic coverage</h3>
    <Measure value={100 * original / total} colour={original < total ? "#ffc77b" : "#7addba"}
      label={number(original, 1) + " of " + number(total, 1) + " km²"} />
    <p>Original Andarax footprint within {count === 1 ? "one municipality" : count + " municipalities"}</p>
    <dl className="field-breakdown">
      {[["Inside the footprint", inside, "#7addba"], ["Partly inside", count - inside - outside, "#ffc77b"],
        ["Outside", outside, "#a9bcb7"]].map(([label, amount, color]) =>
        <div key={label}><dt><i style={{ background: color }}/>{label}</dt><dd>{amount}</dd></div>)}
    </dl>
  </section>;
}

function TreeFacts({ item, frame, active, manifest, definition }) {
  const historical = definition === historicalTreeEvidence;
  const { weights, requireAll } = readModel(definition, definition.published(manifest));
  const shares = modelWeights(weights);
  const info = treeCoverage(manifest, item.id, frame?.year);
  const recorded = frame?.treeCoverage;
  return <>
    {frame && <section className="field-block">
      <h3>Score coverage</h3>
      {frame.regionalTree && Number.isFinite(frame.coverage) &&
        <Measure value={frame.coverage} colour="#89dca7"
          label={(active ? frame.year : "Latest · " + frame.year) + " · approved mainland"} />}
      {info?.pilot ? <p className="field-note warning">{info.detail}</p> : !frame.regionalTree ?
        <p>{frame.year} · Original Andarax study only</p> : info?.earlyHeight && <p>{info.detail}</p>}
      {frame.canopySource && <p>{terms(frame.year + " cover · " + frame.canopySource)}</p>}
      <p>Coverage counts cells with a score. Evidence quality measures the support for that score.</p>
    </section>}
    <section className="field-block">
      <h3>Model inputs</h3>
      <div className="field-bar field-weights" aria-hidden="true">
        {definition.inputs.map(({key}, i) => shares[key] > 0 &&
          <span key={key} style={{flex: shares[key], background: inputColors[i]}}/>)}
      </div>
      <dl className="field-breakdown">
        {definition.inputs.map(({key, title}, i) =>
          <div key={key}><dt><i style={{background:inputColors[i]}}/>{title}</dt>
            <dd>{shares[key] > 0 ? number(shares[key], 1) + "%" : "Off"}</dd></div>)}
      </dl>
      <p>A score needs tree cover or height for that year. {requireAll ?
        "All selected inputs must be available." : "Missing inputs redistribute their weight to the available inputs."}</p>
      {recorded && !historical && <details>
        <summary>{frame.year} · Input coverage</summary>
        <p>Share of the approved mainland with each input, before weighting.</p>
        {definition.inputs.map(({key, title}, i) => <div key={key} className="history-coverage-row">
          <span>{title}</span>
          <progress value={recorded[key] || 0} max={100} aria-label={title + " coverage"} style={{accentColor:inputColors[i]}}/>
          <span>{Number.isFinite(recorded[key]) ? coveragePercent(recorded[key]) : "—"}</span>
        </div>)}
        <small>— No coverage recorded</small>
      </details>}
    </section>
  </>;
}

function RainFacts({ region, frame }) {
  const rain = region.rainfall;
  const years = rain.periods?.annual?.count;
  return <section className="field-block">
    <h3>Coverage &amp; time</h3>
    <div className="field-stats">
      <span><b>{region.municipalities.length}</b>{region.municipalities.length === 1 ? "municipality" : "municipalities"}</span>
      {!!years && <span><b>{years}</b>full years</span>}
      <span><b>~2.5 km</b>source grid</span>
    </div>
    <dl className="field-facts">
      <div><dt>Source</dt><dd>{terms("CSIC · PTI-grid Iberia")}</dd></div>
      <div><dt>Daily data</dt><dd>{statusRange(rain.start, rain.end)}</dd></div>
      {frame?.label && <div><dt>Map period</dt><dd>{frame.label}</dd></div>}
    </dl>
    <p className="field-note">Nearby sites in one grid cell share the same rainfall estimate. Coastal gaps stay blank.</p>
  </section>;
}

function FireFacts({ manifest, wildfires }) {
  if (!wildfires?.features || !wildfires.available) return null;
  const { features, analysis } = wildfires;
  const pilots = features.filter(f => manifest.eco?.fires?.[f.id]?.pilot).length;
  return <section className="field-block">
    <h3>Fire catalogue · active area</h3>
    <div className="field-stats">
      <span><b>{features.length}</b>{features.length === 1 ? "record" : "records"}</span>
      <span><b>{features.filter(f => analysis?.[f.id]?.comparison).length}</b>with pairs</span>
      <span><b>{pilots}</b>{pilots === 1 ? "pilot study" : "pilot studies"}</span>
    </div>
    <p>Solid red outlines show official perimeters. Dashed outlines are provisional. A dot marks a reported location.</p>
  </section>;
}

function TopographyFacts({ item, municipalities = [] }) {
  const preview = municipalities.filter(m => m.proposed === false).length;
  return <section className="field-block">
    <h3>Offline topography</h3>
    <dl className="field-facts">
      <div><dt>Source</dt><dd>{terms(item.source || "IGN / CNIG · MTN25")}</dd></div>
      <div><dt>Map scale</dt><dd>1:25,000</dd></div>
      <div><dt>Coverage</dt><dd>{item.regionalReference
        ? item.municipalities + " approved municipalities · mainland"
        : "Original Andarax extract"}</dd></div>
      {item.regionalReference && municipalities.length > 0 && <div><dt>Selected</dt>
        <dd>{municipalities.length - preview} of {municipalities.length} in the approved area</dd></div>}
    </dl>
    {item.regionalReference && preview > 0 && <p className="field-note warning">
      Preview-only municipalities are outside the approved coverage.
    </p>}
    {!item.regionalReference && item.partialArea && <p className="field-note warning">
      The saved extract does not cover the full selection.
    </p>}
  </section>;
}

export function FieldFacts({ item, manifest, calculation, frame, active, wildfires }) {
  const region = manifest.regional;
  if (item.surveyFootprint) return <section className="field-block">
    <h3>Alhama · 8 × 8 km field map</h3>
    {item.outside ? <p className="field-note warning">The selected municipalities are outside this survey. Include Alhama de Almería to see the paths.</p> :
      <p>Blue cells drain at least 2 hectares. Small gullies can stay blank. A gap does not rule out a channel or a wall.</p>}
    <p>Compare with Mapped watercourses or switch on Watercourses in OpenStreetMap. The download covers the full local survey.</p>
  </section>;
  if (item.id === "mtn25") return <TopographyFacts item={item} municipalities={region?.municipalities}/>;
  if (calculation) return <TreeFacts {...{ item, manifest, frame, active }} definition={calculation}/>;
  if (item.id === "wildfires") return <FireFacts {...{ manifest, wildfires }}/>;
  if (item.regional && item.id.startsWith("eco-rain") && region?.rainfall?.ready)
    return <RainFacts region={region} frame={frame}/>;
  if (item.regionalTree && frame) return <section className="field-block">
    <h3>Survey coverage · {frame.year}</h3>
    {frame.regionalTree ? <Measure value={frame.coverage} label="Approved mainland" colour="#89dca7"/> :
      <p>{frame.year === 2014 ? "Pilot fires and selected sites" : "Original Andarax study"}</p>}
    {frame.year === 2014 && item.id === "eco-height" && <p>Ambiguous zero heights stay blank.</p>}
    {frame.dataSource && <p>{terms(frame.dataSource)}</p>}
  </section>;
  return <>
    {item.archiveScope && !item.dynamicsScope && <GeographicCoverage municipalities={region?.municipalities}/>}
    {["ndmi", "ndvi", "rgb"].includes(item.id) && frame && <section className="field-block">
      <h3>{active ? "Observation" : "Latest observation"} · {statusDate(frame.captured)}</h3>
      <dl className="field-facts">
        <div><dt>Source</dt><dd>{terms("Copernicus Sentinel-2 L2A")}</dd></div>
        <div><dt>Catalogue</dt><dd>Element 84 Earth Search</dd></div>
        <div><dt>Bands</dt><dd>{item.id === "ndmi" ? "Near and shortwave infrared · 20 m"
          : item.id === "ndvi" ? "Red and near infrared · 10 m" : "Red, green and blue · 10 m"}</dd></div>
        {Number.isFinite(frame.coverage) && <div><dt>Valid pixels</dt>
          <dd>{coveragePercent(frame.coverage)} of original footprint</dd></div>}
      </dl>
      {item.id === "ndmi" && <p>Use Inspect pixels to read moisture on this map. The greenness chart uses {terms("NDVI")}.</p>}
    </section>}
  </>;
}

const links = {
  "ndmi": [monthlyId, "eco-rain"], "ndvi": [monthlyId, "ndmi"], "ndvi-3day-hls": [monthlyId, "ndvi"],
  [monthlyId]: ["ndvi-3day-hls", "eco-annual"], "eco-score": ["eco-support", "eco-history-score"],
  "eco-winter": [monthlyId, "eco-summer", "eco-contrast"],
  "eco-contrast": [monthlyId, "eco-winter", "eco-summer"],
  "eco-stability": [monthlyId, "eco-annual", "eco-score"],
  "eco-quality": [monthlyId, "eco-annual", "eco-sensitivity"],
  "eco-support": ["eco-score"], "eco-history-score": ["eco-history-support", "eco-score"],
  "eco-history-support": ["eco-history-score"], "eco-canopy": ["eco-score", "eco-height"],
  "eco-height": ["eco-score", "eco-canopy"], "eco-controls": ["eco-recovery", monthlyId],
  "eco-recovery": ["eco-controls", monthlyId], "eco-discrepancy": ["eco-recovery", "eco-canopy"],
  "eco-rain-daily": ["eco-rain", "eco-rain-annual"], "eco-rain-trend": ["eco-rain-relative", "eco-rain-confidence"],
  "eco-rain-relative": ["eco-rain-trend"], "eco-rain-confidence": ["eco-rain-trend"],
  "osm": ["mtn25", "ign-imagery"], "ign-imagery": ["mtn25", "osm"], "mtn25": ["osm", "ign-imagery"],
};

export function FieldLinks({ item, inspectLayer, manifest }) {
  if (!inspectLayer) return null;
  const targets = links[item.id] ?? (item.dynamicsScope ? [monthlyId] :
    item.id.startsWith("eco-rain") ? ["eco-rain-daily", "eco-rain-trend"] : []);
  const names = { [monthlyId]: "monthly NDVI", "ign-imagery": "online imagery", osm: "OpenStreetMap" };
  return targets.map(id => {
    const target = manifest.layers.find(l => l.id === id);
    if (!target && !(manifest.contextMap && ["ign-imagery", "osm"].includes(id))) return null;
    if (["eco-controls", "eco-recovery"].includes(id) && !item.frames?.some(f =>
      f.fireId && target.frames?.some(t => t.fireId === f.fireId))) return null;
    return <button key={id} type="button" className="field-link" onClick={() => inspectLayer(id)}
      aria-label={"Inspect " + (names[id] || target.title) + " details"}>
      Inspect {hintTerms(names[id] || target.title)} <span aria-hidden="true">→</span>
    </button>;
  });
}
