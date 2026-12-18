import React, { useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { layerStatus, osmStatus, wildfireSources } from "./layer-status.js";
import { gridLabel, guideFor, weatherCoverage } from "./layer-descriptions.js";
import { MapReading } from "./map-reading.jsx";
import { osmDetails, osmDefaults } from "./terrain-osm.js";
import { terms, hintTerms } from "./terms.jsx";
import { LayerHint } from "./layer-hint.jsx";
import { MapHistory, statusRange, statusDate } from "./map-history.jsx";
import { MapImports } from "./map-imports.jsx";
import { LayerActions } from "./layer-actions.jsx";
import { DynamicsGuide } from "./dynamics-coverage.jsx";
import { dynamicsBadge } from "./regional-dynamics.js";
import { observationBadge, observationFrameText } from "./regional-ndvi.js";
import { calculationFor, historicalTreeEvidence, inputColors, treeEvidence } from "./calculated-layers.js";
import { coveragePercent } from "./timeline.js";
import { FieldFacts, FieldLinks } from "./field-facts.jsx";
import "./layer-status.css";
import "./field-inspector.css";

const wildfireLayer = { id: "wildfires", title: "Wildfires" };
const toneIcons = { ready: "✓", running: "◐", warning: "!", failed: "!", muted: "○" };

function StatusMark({ status, pill = false, passive = false }) {
  if (!status?.label) return null;
  const tone = status.tone || "muted";
  return <span className={"layer-status-mark" + (pill ? " layer-status-pill" : "")} data-tone={tone}>
    <span aria-hidden="true">{toneIcons[tone] || toneIcons.muted}</span><span>{terms(status.label, passive)}</span>
  </span>;
}

function LayerRowText({ item, status }) {
  const through = statusDate(status.history?.through);
  const missing = status.badge.label === "Update needed" && status.history?.missingCaptures;
  const additional = item.dynamicsScope?.extended;
  return <span className="layer-row-text">
    <span className="layer-row-title">{hintTerms(item.title)}</span>
    {status.sourceSummary && <span className="layer-row-source">{hintTerms(status.sourceSummary)}</span>}
    <span className="layer-row-status">
      <StatusMark status={status.badge} pill passive />
      {additional > 0 && !item.dynamicsScope.complete && !status.frameBadge ?
        <span className="layer-row-through">{additional} {additional === 1 ? "map" : "maps"} extended</span>
        : missing > 0 ? <span className="layer-row-missing">{missing.toLocaleString("en-GB")} missing</span>
        : through && !status.frameBadge && <span className="layer-row-through">Through {through}</span>}
    </span>
  </span>;
}

function StatusCell({ status }) {
  return <>
    <StatusMark status={status} />
    {status?.detail && <span className="layer-checkpoint-detail">{terms(status.detail)}</span>}
  </>;
}

const checkpoints = [
  ["access", "Source access", "Shows whether the provider requires an account. Public imagery can be requested without signing in. The provider checks any required token when a download starts."],
  ["onDisk", "On this PC", "Shows which files the archive can confirm are saved locally. You can have a finished map even if the original image files are unavailable."],
  ["inMaps", "Maps built", "Shows whether this source contributed to the version loaded in the viewer. An update can use newer captures from disk."],
];
const viewerHint = "A selected layer is on the map. A layer that is ready to display can be selected now. Overlays can be switched on independently.";

function InputMatrix({ inputs }) {
  return <div className="layer-input-scroll">
    <table className="layer-input-table">
      <thead><tr>
        <th scope="col">Data source</th>
        {checkpoints.map(([field, label, hint]) => {
          const heading = field === "inMaps" ? "In built maps" : label;
          return <LayerHint key={field} as="th" scope="col" hint={hint} label={heading} aria-label={heading}>
            {heading}
          </LayerHint>;
        })}
      </tr></thead>
      <tbody>{inputs.map((input) => <tr key={input.name + input.provider}>
        <th scope="row">
          <span className="layer-input-name">{terms(input.name)}</span>
          {input.provider && input.provider !== input.name && <span className="layer-input-provider">{terms(input.provider)}</span>}
        </th>
        {checkpoints.map(([field, label, hint]) => <LayerHint key={field} as="td" hint={hint} label={label} indicator={false}>
          <StatusCell status={input[field]} />
        </LayerHint>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

function LayerCheckpoints({ input, inViewer }) {
  return <dl className="layer-checkpoints">
    {[...checkpoints, ["viewer", "In viewer", viewerHint]].map(([field, label, hint]) => (
      <LayerHint key={field} label={label} hint={hint}>
        <dt>{label}</dt>
        <dd><StatusCell status={field === "viewer" ? inViewer : input[field]} /></dd>
      </LayerHint>
    ))}
  </dl>;
}

function LayerUpdate({ update }) {
  if (!update) return null;
  const dates = statusRange(update.from, update.through);
  const checked = statusDate(update.checkedDate);
  return <div className="layer-status-update" data-tone={update.tone || "muted"}>
    <strong>{terms(update.label)}</strong>
    {(update.nextProvider || dates || checked) && <p>
      {terms([update.nextProvider, dates, checked && "Last attempt " + checked].filter(Boolean).join(" · "))}
    </p>}
    {update.detail && <p>{terms(update.detail)}</p>}
  </div>;
}

function HistoricalCoverage({ frame, active }) {
  if (!frame) return <p className="layer-help-meta">Open Edit model to preview saved years and prepare the 30 m maps.</p>;
  return <section className="history-coverage" aria-label="Historical input coverage">
    <div className="layer-history-heading">
      <strong>{frame.year} · {active ? "Displayed year" : "Latest saved year"}</strong>
      <span>{coveragePercent(frame.coverage)} of mainland scored</span>
    </div>
    <p>{terms(frame.historySources?.join(" · ") || frame.dataSource)}</p>
    {frame.selectedInputs > 1 && <p>
      <strong>{coveragePercent(frame.completeInputCoverage)}</strong> of the mainland has all {frame.selectedInputs} selected inputs.
      {frame.singleInputCoverage > 0 && <> One input alone determines the score across <strong>{coveragePercent(frame.singleInputCoverage)}</strong> of the mainland.</>}
    </p>}
    {frame.proxyCoverage > 0 && <p className="history-proxy">
      <b>Median height only · {coveragePercent(frame.proxyCoverage)} of mainland</b><br/>
      In these scored cells {terms("GPW")} estimates median vegetation height, including shrubs.
      This gives weaker evidence for trees. Requiring all five inputs excludes these cells.
    </p>}
    <small>Available inputs across the mainland, before weighting</small>
    {historicalTreeEvidence.inputs.map(({key, title}, index) => {
      const value = frame.treeCoverage?.[key];
      return Number.isFinite(value) && <div key={key} className="history-coverage-row">
        <span>{title}</span>
        <progress value={value} max={100} aria-label={title + " coverage"} style={{accentColor: inputColors[index]}} />
        <span>{coveragePercent(value)}</span>
      </div>;
    })}
    <small>Coverage and raster downloads refer to all approved mainland municipalities.</small>
  </section>;
}

export function ProcessingGuide({ item, activeFrame, guide }) {
  const scenes = activeFrame?.sourceIds?.filter((scene) => typeof scene === "string" && !scene.includes("/"));
  const sourceUrl = item.regionalTree && activeFrame?.sourceUrl || item.sourceUrl;
  return <details className="layer-processing">
    <summary>Processing and validation</summary>
    <dl>
      {[
        ["Source data", guide.source],
        ["Pre-processing", guide.preprocessing],
        ["Viewer processing", guide.processing],
        ["Compare with", guide.compare],
      ].map(([label, text]) => text && <div key={label}><dt>{label}</dt><dd>{terms(text)}</dd></div>)}
    </dl>
    {item.archiveScope && (item.outside || item.partialArea || item.dynamicsScope || item.regionalNdvi || item.regionalMoisture) && <p className="layer-help-meta">
      {item.dynamicsScope ? (item.outside ? "Only prepared regional dates are listed. Raster downloads are unavailable outside the original Andarax area."
        : "Regional maps use local monthly NDVI. Raster downloads cover the original Andarax area only.")
        : item.regionalMoisture || item.id.startsWith("ndvi") ? "Additional municipalities appear only on prepared dates. Archive exports cover the original Andarax area."
        : "This archive layer covers the original Andarax area. Other selected areas may be blank."}
    </p>}
    {item.regional && item.product === "structure" && <p className="layer-help-meta">
      The exported raster covers the study footprint, which can extend beyond the active municipalities.
      {item.scope?.excludedHa > 0 && " The survey excludes " + item.scope.excludedHa + " ha outside its coverage."}
    </p>}
    {activeFrame?.dataSource && !activeFrame.historySources && <p className="layer-help-meta">
      {terms([activeFrame.survey, activeFrame.dataSource].filter(Boolean).join(" · "))}
    </p>}
    {scenes?.length > 0 && <p className="layer-help-meta">Displayed source scenes {terms(scenes.join(", "))}</p>}
    {activeFrame?.interval === "month" && activeFrame.periodStart && activeFrame.periodEnd && <p className="layer-help-meta">
      {activeFrame.periodStart} to {activeFrame.periodEnd}
      {activeFrame.sourceDates && <> · {activeFrame.sourceDates.length} clear dates</>}
      {activeFrame.acquisitions && <> · {activeFrame.acquisitions.length} contributing Landsat scenes</>}
    </p>}
    {item.ndviSeries && <p className="layer-help-meta">Source dates and validation details are available with the map.</p>}
    {sourceUrl && <a className="layer-source-link" href={sourceUrl} target="_blank" rel="noreferrer">Source documentation ↗</a>}
  </details>;
}

function OsmOptions({ terrain, reference, updateReference }) {
  const { status, error, busy, action } = terrain;
  const meta = status?.osm;
  const preferences = terrain.osmPreferences;
  const running = status?.state === "running" || status?.state === "pausing";
  if (!meta?.studyOverlay) {
    const resume = ["paused", "failed"].includes(status?.state);
    return <div className="osm-prepare">
      <p>{!status ? "Checking local maps…" : running ? status.stage : meta
        ? "Prepare the study area from the saved Andalucía extract. The surroundings stay available."
        : "Prepare the offline maps once for both 2D and 3D. The viewer reuses any saved terrain and Andalucía extract."}</p>
      {(error || status?.error) && <p className="import-notice" role="alert">{error || status.error}</p>}
      {running && <p role="status">{status.detail}</p>}
      {status && !running && <button className="layer-primary" type="button" disabled={busy}
        onClick={() => terrain.prepareRegional ? terrain.prepareRegional("osm") : action(resume ? "resume" : "start")}>
        {terrain.prepareRegional ? "Prepare regional OpenStreetMap" : resume ? "Resume preparation" : "Prepare OpenStreetMap"}</button>}
    </div>;
  }
  function toggle(key) {
    const next = { ...reference, [key]: !reference[key] };
    next.enabled = osmDetails.some(([option]) => next[option]);
    updateReference("osm", next);
  }
  return <section className="osm-options" aria-label="OpenStreetMap details">
    <div className="osm-heading">
      <strong>Inside the study area</strong>
      <button type="button" onClick={() => updateReference("osm", { ...osmDefaults, enabled: true })}>Reset details</button>
    </div>
    <div className="osm-choices">
      {osmDetails.map(([key, name, color]) => <label key={key}>
        <input type="checkbox" checked={reference[key]} onChange={() => toggle(key)} />
        <span className={"osm-sample " + key} aria-hidden="true" style={{ color }}>{key === "places" && "Aa"}</span>
        {name}
      </label>)}
    </div>
    <p>Zoom in for smaller villages, streets and paths. Blue lines show mapped channels, which may be dry.</p>
    <p>Prepared {statusDate(meta.preparedAt)} · Same features on every date.</p>
    {preferences.error ? <div className="import-notice" role="alert">
      {preferences.error} <button type="button" onClick={preferences.retry}>Retry</button>
    </div> : <p role="status">{preferences.saving ? "Saving…" : "Visibility, details and opacity save automatically on this PC."}</p>}
  </section>;
}

function RegionalObservationGuide({ scope, frame, regionalPreparation, dismiss }) {
  const { job, total, checked, dates, available, provisional, retained } = scope;
  const moisture = job === "ndmi";
  return <section className="dynamics-coverage" aria-label={moisture ? "Regional moisture coverage" : "Regional greenness coverage"}>
    <strong>Beyond the original Andarax area · {total} {total === 1 ? "municipality" : "municipalities"}</strong>
    {frame?.regionalCoverage && <p>{statusDate(frame.captured)} · {observationFrameText(frame)}</p>}
    <p>{checked} of {dates} dates checked across all added areas. {available} {available === 1 ? "date" : "dates"} with some usable data.</p>
    <p>Each area is the part of a municipality outside the original archive. A completed check can find no clear pixels.</p>
    {moisture && <p>Regional maps use the original 20 m moisture capture dates. Choose a municipality and dates in Regional data to extend coverage.</p>}
    {provisional && <p>Provisional maps may change as observations arrive{job === "monthly" && " and the monthly results are validated"}.</p>}
    {retained && <p>Some earlier observations were kept because the update had less usable data.</p>}
    {regionalPreparation && <div className="layer-job-actions">
      <button type="button" className="layer-primary" onClick={() => {
        dismiss();
        regionalPreparation(null, job);
      }}>{moisture ? "Prepare regional moisture" : "Review regional preparation"}</button>
    </div>}
  </section>;
}

function OpacityControl({ item, reference, updateReference, slider }) {
  const amount = reference.opacity;
  return <label className="reference-opacity">
    <span>Opacity</span>
    <input ref={slider} type="range" min="0" max="100" value={amount}
      aria-label={item.title + " opacity"} aria-valuetext={amount + "%"}
      onChange={(event) => updateReference(item.id, { opacity: Number(event.target.value) })} />
    <output>{amount}%</output>
  </label>;
}

function PreparationActions({ item, status, prepareEco, imports, dismiss }) {
  if (item.kind === "online") return null;
  if (prepareEco && (item.id.startsWith("eco-") || item.regional)) {
    return <button className="eco-primary" type="button" onClick={() => { dismiss(); prepareEco(item.id); }}>
      {item.dynamicsScope ? "Check regional monthly NDVI" : "Review preparation"}</button>;
  }
  return imports && <LayerActions imports={imports} status={status} item={item} dismiss={dismiss} />;
}

function viewerState(item, reference, active, status) {
  const overlay = reference || item.id === "wildfires";
  return active ? { label: overlay ? "Overlay visible" : "Selected", tone: "ready" }
    : status.ready ? { label: overlay ? "Overlay hidden" : "Ready to display", tone: "muted" }
      : { label: "Not loaded", tone: "muted" };
}

function LayerGuide({ detail, item, guide, status, id, activeFrame, active, reference, updateReference, terrain, imports, prepareEco, regionalPreparation, editCalculation, dismiss, keepOpen, closeLater }) {
  const calculation = editCalculation && calculationFor(item.id);
  const { anchor, pinned, trigger } = detail;
  const resolution = gridLabel(item.resolution);
  const opacity = useRef(null);
  const closeButton = useRef(null);
  useEffect(() => {
    if (pinned) (opacity.current ?? closeButton.current)?.focus({ preventScroll: true });
  }, [pinned, item.id]);
  const inputs = status.inputs || [];
  const desiredWidth = inputs.length > 1 ? 640 : 530;
  const width = Math.min(desiredWidth, Math.max(Math.min(340, window.innerWidth - 24), window.innerWidth - anchor.right - 20));
  const left = Math.max(12, Math.min(anchor.right + 8, window.innerWidth - width - 12));
  const mapArea = trigger.closest(".workspace")?.querySelector(".maps")?.getBoundingClientRect();
  const upper = Math.max(12, (mapArea?.top ?? 0) + 8);
  const lower = Math.max(upper + 80, Math.min(window.innerHeight - 12, (mapArea?.bottom ?? window.innerHeight) - 8));
  const observations = item.regionalMoisture ?? item.regionalNdvi;
  const desiredHeight = (inputs.length > 1 ? 610 : 535) + (observations ? 180 : 0)
    + (reference ? 34 : 0) + (item.id === "osm" ? 100 : 0) + (status.history.sourceDates?.length ? 55 : 0);
  const top = Math.max(upper, Math.min(anchor.top - 8, lower - desiredHeight));
  const inViewer = viewerState(item, reference, active, status);

  return createPortal(
    <div id={id} role="dialog" aria-labelledby={id + "-title"} aria-describedby={id + "-description"}
      className="layer-help layer-status-card" style={{ width, left, top, maxHeight: lower - top }}
      onPointerEnter={keepOpen} onPointerLeave={closeLater} onBlur={(event) => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) closeLater();
      }}>
      <div className="layer-card-heading">
        <div>
          <strong id={id + "-title"}>{terms(item.title)}</strong>
          {(status.sourceSummary || resolution) && <p>
            {terms([status.sourceSummary, resolution && resolution + " grid"].filter(Boolean).join(" · "))}
          </p>}
        </div>
        <div className="layer-card-actions">
          <StatusMark status={status.badge} pill />
          <button className="layer-close-card" ref={closeButton} type="button" aria-label="Close layer details"
            onClick={() => dismiss(true)}>×</button>
        </div>
      </div>
      <p className="layer-description" id={id + "-description"}>{terms(guide.use)}</p>
      <MapReading {...{item,guide}}/>
      {calculation && <div className="calc-open">
        <button type="button" className="eco-primary" onClick={() => { dismiss(); editCalculation(calculation.id); }}>
          <svg width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.6" viewBox="0 0 20 20" aria-hidden="true">
            <path d="M2 5h4m4 0h8M2 14h9m4 0h3"/><circle cx="8" cy="5" r="2"/><circle cx="13" cy="14" r="2"/>
          </svg> Edit model</button>
        <span>Inspect inputs, adjust weights and preview the result.</span>
      </div>}
      {calculation === treeEvidence && <>
        <p className="layer-help-meta">
          {item.frames?.at(-1)?.year && <b>Latest saved year · {item.frames.at(-1).year}. </b>}
          A 10 m score needs tree cover or height for that year. Later {terms("NDVI")} alone cannot extend the timeline.
          {activeFrame?.canopySource && <> {activeFrame.year} cover · {terms(activeFrame.canopySource)}.</>}
        </p>
        {prepareEco && <div className="calc-open">
          <button type="button" className="eco-primary" onClick={() => { dismiss(); prepareEco("eco-canopy"); }}>
            Review canopy surveys</button>
          <span>Check for later years with Copernicus Data Space access, then recalculate. The 30 m score uses separate inputs.</span>
        </div>}
      </>}
      {calculation === historicalTreeEvidence ?
        <HistoricalCoverage frame={activeFrame?.historySources ? activeFrame : item.frames?.at(-1)} active={!!activeFrame?.historySources} /> :
        item.regionalTree && <p className="layer-help-meta">
        {activeFrame?.regionalTree ? "Coverage "+coveragePercent(activeFrame.coverage)+" of the approved mainland. " +
          (activeFrame.year === 2014 ? "The 2014–15 survey keeps positive laser heights only. Zero heights are ambiguous." :
            "Raster downloads include all approved mainland municipalities.") :
          activeFrame?.year === 2014 ? "2014 uses laser heights around pilot fires and selected sites. Check the optional mainland survey in Preparation." :
          activeFrame ? "Original Andarax study only." : "Survey coverage varies by year. Select a date to check its footprint."}
      </p>}
      {item.dynamicsScope && <DynamicsGuide layer={item} frame={activeFrame} />}
      {observations && <RegionalObservationGuide scope={observations} frame={activeFrame}
        regionalPreparation={regionalPreparation} dismiss={dismiss} />}
      <ProcessingGuide item={item} activeFrame={activeFrame} guide={guide} />
      {!calculation && (item.id === "osm"
        ? <OsmOptions terrain={terrain} reference={reference} updateReference={updateReference} />
        : <PreparationActions {...{item, status, prepareEco, imports, dismiss}} />)}
      {reference && status.ready && <OpacityControl {...{item, reference, updateReference}} slider={opacity}/>}
      {inputs.length > 0 && <div className="layer-status-sources">
        <strong className="layer-section-title">Source data</strong>
        {inputs.length === 1 ? <>
          <p className="layer-source-origin">
            {terms(inputs[0].name)}{inputs[0].provider && inputs[0].provider !== inputs[0].name && terms(" · " + inputs[0].provider)}
          </p>
          <LayerCheckpoints input={inputs[0]} inViewer={inViewer} />
        </> : <>
          <InputMatrix inputs={inputs} />
          <LayerHint as="p" className="layer-viewer-state" label="In viewer" hint={viewerHint}>
            In viewer <StatusMark status={inViewer} pill />
          </LayerHint>
        </>}
      </div>}
      {!item.dynamicsScope && item.kind !== "online" && <MapHistory history={status.history} />}
      {imports?.status?.ndviSeries?.[status.jobId]?.state !== "running" && <LayerUpdate update={status.update} />}
    </div>, document.body);
}

export function InspectorHeading({ field, title, kind, status, active, onClose, starred, onStar, primary, actions, children, pinned, togglePin, moveHandle }) {
  const number = field?.number ? String(field.number).padStart(2, "0") : "";
  return <header className="field-intro" data-number={number}>
    <div className="field-detail-bar">
      {moveHandle}
      <span>Layer details</span>
      {togglePin && <button type="button" aria-pressed={pinned} onClick={togglePin} className="field-pin"
        aria-label="Pin layer details" title={pinned ? "Allow hover previews" : "Keep these details open while browsing"}>
        <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill={pinned ? "currentColor" : "none"}
          stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round">
          <path d="M7 3h10v2l-1.5 1v5l3.5 3.5V16H5v-1.5L8.5 11V6L7 5zM12 16v6"/>
        </svg>
      </button>}
      {onStar && <button type="button" aria-pressed={starred} onClick={onStar}
        aria-label={(starred ? "Remove " : "Add ") + title + (starred ? " from My layers" : " to My layers")}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill={starred ? "currentColor" : "none"}
          stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
          <path d="m12 2.5 3 6.1 6.8 1-4.9 4.7 1.2 6.7-6.1-3.1L5.9 21l1.2-6.7-4.9-4.7 6.8-1z"/>
        </svg>
      </button>}
      <button type="button" aria-label="Close layer details" onClick={onClose}>×</button>
    </div>
    <div className="field-heading">
      <h2>{terms(title)}</h2>
      {primary}
    </div>
    {field && <div className="field-crumb">{number && number + " · "}{field.title}</div>}
    <div className="field-caption"><span>{terms(kind)}{active && " · On map"}</span><StatusMark status={status} pill /></div>
    {children && <p className="layer-description">{children}</p>}
    {actions}
  </header>;
}

function InspectorSources({ item, status, inViewer, guide, activeFrame }) {
  return <section className="field-block">
    <h3>Source &amp; history</h3>
    {status.sourceSummary && <p>{terms(status.sourceSummary)}</p>}
    {!item.dynamicsScope && item.kind !== "online" && <MapHistory history={status.history} />}
    {status.inputs?.length > 0 && <details>
      <summary>Source data and status</summary>
      {status.inputs.map(input => <div key={input.name + input.provider}>
        <p className="layer-source-origin">
          {terms(input.name)}{input.provider && input.provider !== input.name && terms(" · " + input.provider)}
        </p>
        <LayerCheckpoints input={input} inViewer={inViewer} />
      </div>)}
    </details>}
    <ProcessingGuide {...{item, activeFrame, guide}} />
  </section>;
}

import { FogGuide } from "./fog-tools.jsx";
import { AtmosphereGuide } from "./atmosphere-tools.jsx";

export function FieldInspector({item, status, activeFrame, active, reference, updateReference, terrain, manifest, imports, eventId, fogPrepare, fogProfile, monthlyView,
  prepareEco, regionalPreparation, editCalculation, field, onClose, starred, onStar, inspectLayer, children, analyze, wildfires, pinned, togglePin, moveHandle}) {
  const calculation = calculationFor(item.id);
  if (item.atmosphere) return <div className="field-detail" key={item.id}>
    <InspectorHeading {...{field, active, onClose, starred, onStar, pinned, togglePin, moveHandle}} title={item.title}
      primary={status.ready && <button className="field-action" type="button" onClick={fogProfile}>Weather profile</button>}
      actions={children} kind={item.atmosphere.settings.mode === "terrain" ? "Local microclimate · CERRA + IGN" :
        "Atmospheric conditions · CERRA"} status={status.badge}>{item.description}</InspectorHeading>
    <AtmosphereGuide item={item}/>
  </div>;
  if (item.fog) return <div className="field-detail" key={item.id}>
    <InspectorHeading {...{field, active, onClose, starred, onStar, pinned, togglePin, moveHandle}} title={item.title}
      primary={status.ready && item.fog.source !== "forecast" && <button className="field-action" type="button" onClick={fogProfile}>Fog profile</button>}
      actions={children} kind={item.fog.source === "forecast" ? "Fog potential · 48 h forecast" : item.fog.source === "legacy" ? "ERA5 reference · 2021–2025" :
        item.fog.status.partial ? "CERRA · partial history" : "CERRA · 2021–2025"} status={status.badge}>{item.description}</InspectorHeading>
    <FogGuide item={item} prepare={fogPrepare}/>
  </div>;
  const guide = guideFor(item, manifest, "andarax");
  const observations = item.regionalMoisture ?? item.regionalNdvi;
  const inViewer = viewerState(item, reference, active, status);
  const mainlandProduct = Object.entries(manifest.regional?.baseProducts || {})
    .find(([,spec])=>spec.layers.includes(item.id))?.[0];
  const frame = active ? activeFrame : item.frames?.at(-1);
  const kind = reference ? "Reference overlay" : item.id === "wildfires" ? "Event overlay" :
    calculation ? "Calculated map" : item.regional && item.id.startsWith("eco-rain") ? "Regional rainfall" :
    ["ndmi", "ndvi"].includes(item.id) ? "Satellite index" : item.kind === "satellite" ? "Satellite imagery" :
    item.kind === "weather" ? "Weather archive" : item.kind === "static" ? "Static map" : "Main map";
  const metric = status.ready && !!item.frames?.length && analyze && (
    item.id === "ndvi-monthly-fused" ? "Greenness" :
    item.id.startsWith("eco-rain") && item.regional && manifest.regional?.rainfall?.ready ? "Rainfall" : null);
  function browseFires() {
    if (wildfires.selected?.id !== eventId && wildfires.features.some(f => f.id === eventId)) wildfires.select(eventId);
    else wildfires.browse();
  }
  const primary = calculation && editCalculation ?
    <button className="field-action" type="button" onClick={() => editCalculation(calculation.id)}>Edit model</button> :
    item.id === "wildfires" ?
    <button className="field-action" type="button" disabled={!wildfires.available} onClick={browseFires}>Browse fires</button> :
    metric ? <button className="field-action" type="button" onClick={() => analyze(metric)}
      aria-label={"Open " + metric.toLowerCase() + " analysis"}>Analyze</button> : null;
  return <div className="field-detail" key={item.id}>
    <InspectorHeading {...{field, active, onClose, starred, onStar, pinned, togglePin, moveHandle}} title={item.title}
      primary={primary} actions={<>
        <MapReading item={item} guide={guide} view={monthlyView}/>
        {item.id !== "wildfires" && children}
      </>}
      kind={[kind, gridLabel(item.resolution)].filter(Boolean).join(" · ")} status={status.badge}>
      {terms(guide.use)}
    </InspectorHeading>
    {reference && <section className="field-block">
      {item.id === "osm" && <OsmOptions {...{terrain, reference, updateReference}} />}
      {status.ready && <OpacityControl {...{item, reference, updateReference}}/>}
      <p className="field-note">Reference maps stay fixed during playback. Probes read the main map underneath.</p>
    </section>}
    <FieldFacts {...{item, manifest, calculation, frame, wildfires, active}} />
    {item.id === "wildfires" && <div className="field-stack">{children}</div>}
    <div className="field-stack">
    {calculation && <section className="field-block">
      <h3>Calculation &amp; updates</h3>
      <p>Preview the inputs and weights before recalculating. Load the results to see the new maps.</p>
      {calculation === treeEvidence && <>
        <p>{item.frames?.at(-1)?.year && <b>Latest saved year · {item.frames.at(-1).year}. </b>}
          A later {terms("NDVI")} map alone cannot extend this series. Check for additional cover surveys with Copernicus Data Space access.</p>
        {prepareEco && <button type="button" onClick={() => prepareEco("eco-canopy")}>Review canopy surveys</button>}
      </>}
      {calculation === historicalTreeEvidence &&
        <HistoricalCoverage frame={frame?.historySources ? frame : null} active={active}/>}
    </section>}
    {item.dynamicsScope && <section className="field-block">
      <h3>Regional coverage</h3>
      <DynamicsGuide layer={item} frame={activeFrame} />
    </section>}
    {observations && <section className="field-block">
      <RegionalObservationGuide scope={observations} frame={activeFrame}
        regionalPreparation={regionalPreparation} dismiss={onClose} />
    </section>}
    <section className="field-block field-commands">
      {metric && <>
        <h3>Use this layer</h3>
        <p>{metric === "Rainfall" ? "Compare rainfall across locations or slopes." :
          "Compare monthly greenness for the selected location or area."}</p>
      </>}
      {mainlandProduct && <><h3>Shared mainland maps</h3>
        <p>{item.regionalBase ? "The map follows the selected municipalities. Downloads cover the approved mainland." :
          "The current map covers the original area. Prepare this product for all approved municipalities."}</p>
        {item.weatherDays && <p>{weatherCoverage(item.weatherDays, manifest.regional.municipalities)}</p>}
        {item.regionalBase && Number.isFinite(frame?.coverage) && item.id !== "watercourses" && <p>{coveragePercent(frame.coverage)} of mainland cells mapped{item.id === "aspect" && ". Flat terrain has no aspect"}.</p>}
        {item.regionalBase && (frame?.municipalCoverage || item.weatherDays?.municipalities) && <details>
          <summary>Coverage by municipality</summary>
          {manifest.regional.municipalities.map(town=>{
            const row = (item.weatherDays?.municipalities || frame.municipalCoverage)[town.id];
            const text = !row ? "Outside this survey" :
              row.features != null ? row.features.toLocaleString()+" mapped segments" :
              item.weatherDays ? row.days.toLocaleString()+" days with readings · "+row.completeDays.toLocaleString()+" with all cells" :
              row.cells ? coveragePercent(100*row.valid/row.cells)+" mapped" : "No grid cells";
            return <p key={town.id}>{town.name} · {text}</p>;
          })}
        </details>}
        <button type="button" className="eco-primary" onClick={()=>regionalPreparation(null,"base-"+mainlandProduct)}>Review shared maps</button></>}
      {!mainlandProduct && !calculation && item.id !== "osm" &&
        <PreparationActions {...{item, status, prepareEco, imports}} dismiss={onClose}/>}
      {imports?.status?.ndviSeries?.[status.jobId]?.state !== "running" && <LayerUpdate update={status.update} />}
      <FieldLinks {...{item, inspectLayer, manifest}}/>
    </section>
    <InspectorSources {...{item, status, inViewer, guide, activeFrame}}/>
    </div>
  </div>;
}

export function useLayerInventory({ groups, selected, activeFrame, terrain, manifest, archiveId, wildfires }) {
  const controller = useContext(MapImports);
  const imports = controller.area === archiveId ? controller : null;
  const importStatus = imports?.connectionError ? null : imports?.status;
  const showWildfires = Boolean(wildfires);
  const events = wildfires?.features;
  const { itemsById, statuses } = useMemo(() => {
    const items = groups.flatMap(([, entries]) => entries);
    if (showWildfires) items.push({ ...wildfireLayer, kind: manifest.wildfires?.available ? "event" : undefined,
      sources: events ? wildfireSources(events) : manifest.wildfires?.sources });
    return {
      itemsById: new Map(items.map((item) => [item.id, item])),
      statuses: new Map(items.map(item => {
        const status = item.id === "osm" ? osmStatus(terrain.status, terrain.error) :
          layerStatus(item, manifest, item.outside ? null : importStatus);
        if (item.dynamicsScope) return [item.id, status];
        const observations = item.regionalMoisture ?? item.regionalNdvi;
        if (item.outside && !item.frames?.length) return [item.id, { ...status, ready: false,
          badge: { tone: "muted", label: observations?.complete ? "No usable pixels" : item.regionalMoisture ? "Prepare moisture" : "Outside coverage" } }];
        if (observations && ["Ready", "Up to date"].includes(status.badge?.label))
          return [item.id, { ...status, badge: observationBadge(observations) }];
        if (item.partialArea && item.frames?.length && status.badge?.label === "Ready")
          return [item.id, { ...status, badge: { tone: "muted", label: item.frames.some(f => f.regionalTile) ? "Partial area" : "Original area" } }];
        return [item.id, status];
      })),
    };
  }, [groups, showWildfires, events, manifest, importStatus, terrain.status, terrain.error]);

  function displayStatus(item) {
    const status = statuses.get(item.id);
    if (item.id === selected && item.dynamicsScope && activeFrame?.captured) {
      return { ...status, badge: dynamicsBadge(item,activeFrame), frameBadge:true };
    }
    if (item.id !== selected || !item.regionalTree || !activeFrame?.year ||
        !["Ready", "Partial area", "Original area"].includes(status.badge?.label)) return status;
    const { year, regionalTree, coverage } = activeFrame;
    const scope = regionalTree ? coveragePercent(coverage) + " mainland" :
      year === 2014 ? "Pilot areas" : "Original area";
    return { ...status, badge: { tone: regionalTree && coverage === 100 ? "ready" : "muted",
      label: year + " · " + scope }, frameBadge: true };
  }
  return { itemsById, statuses, displayStatus, imports };
}

export function LayerList({ groups, selected, activeFrame, chooseLayer, references, updateReference, terrain, manifest, archiveId, wildfires, prepareEco, regionalPreparation, editCalculation }) {
  const { itemsById, statuses, displayStatus, imports } = useLayerInventory({
    groups, selected, activeFrame, terrain, manifest, archiveId, wildfires,
  });
  const [detail, setDetail] = useState(null);
  const timer = useRef(null);
  const returnFocus = useRef(null);
  const suppressFocus = useRef(null);
  const id = useId();
  const openItem = detail && itemsById.get(detail.id);


  function keepOpen() {
    clearTimeout(timer.current);
  }

  function dismiss(restoreFocus = false) {
    keepOpen();
    const trigger = returnFocus.current;
    returnFocus.current = null;
    setDetail(null);
    if (restoreFocus && trigger?.isConnected) {
      suppressFocus.current = trigger;
      trigger.focus({ preventScroll: true });
      suppressFocus.current = null;
    }
  }

  function show(event, item, pinned = false) {
    // A touch focuses the pin before click. Opening now can cover it and swallow that tap.
    if (event.type === "focus" && !event.target.matches(":focus-visible")) return;
    if (!pinned && (event.pointerType === "touch" || detail?.pinned || suppressFocus.current === event.currentTarget)) return;
    keepOpen();
    const target = event.currentTarget;
    const trigger = target.closest(".status-layer-row") ?? target;
    const open = () => {
      returnFocus.current = pinned ? target : null;
      setDetail({ id: item.id, trigger, pinned, anchor: trigger.getBoundingClientRect() });
    };
    // A diagonal path to a button can cross several neighbouring rows.
    // Entering the card cancels the switch. Clicks and keyboard focus are immediate.
    if (!pinned && event.pointerType && detail && detail.id !== item.id) timer.current = setTimeout(open, 220);
    else open();
  }

  function hoverEvents(item) {
    return {
      onPointerEnter: (event) => show(event, item),
      onPointerMove: (event) => {
        if (detail && detail.id !== item.id && event.movementX > 0) show(event, item);
      },
      onPointerLeave: closeLater,
    };
  }

  function closeLater() {
    keepOpen();
    if (detail?.pinned) return;
    timer.current = setTimeout(() => {
      // Keyboard users can stay in the menu even after the pointer moves away.
      const card = document.getElementById(id);
      if (!card?.matches(":hover") && !card?.querySelector(":focus-visible")) setDetail(null);
    }, 500);
  }

  useEffect(() => {
    const escape = (event) => {
      if (event.key === "Escape") dismiss(true);
    };
    const dismissOutside = (event) => {
      const pin = returnFocus.current;
      if (!pin || event.target.closest?.(".layer-status-card, .term-definition") || pin.closest(".status-layer-row")?.contains(event.target)) return;
      dismiss();
    };
    const positionHelp = (event) => {
      if (event.target.closest?.(".layer-status-card, .term-definition")) return;
      setDetail((current) => {
        if (!current?.trigger.isConnected) return null;
        const anchor = current.trigger.getBoundingClientRect();
        const sidebar = current.trigger.closest(".sidebar")?.getBoundingClientRect();
        if (sidebar && (anchor.bottom <= sidebar.top || anchor.top >= sidebar.bottom)) {
          return current.pinned ? current : null;
        }
        return { ...current, anchor };
      });
    };
    window.addEventListener("keydown", escape);
    window.addEventListener("scroll", positionHelp, true);
    window.addEventListener("resize", positionHelp);
    document.addEventListener("pointerdown", dismissOutside);
    return () => {
      clearTimeout(timer.current);
      window.removeEventListener("keydown", escape);
      window.removeEventListener("scroll", positionHelp, true);
      window.removeEventListener("resize", positionHelp);
      document.removeEventListener("pointerdown", dismissOutside);
    };
  }, []);

  function detailToggle(item) {
    const isOpen = detail?.id === item.id;
    const isPinned = isOpen && detail.pinned;
    return <button type="button" className="reference-details layer-detail-toggle" aria-label={"Pin " + item.title + " details"}
      title={isPinned ? "Unpin and close layer details" : "Pin layer details open"} aria-pressed={isPinned}
      aria-haspopup="dialog" aria-expanded={isOpen} aria-controls={isOpen ? id : undefined}
      onFocus={(event) => show(event, item)} onClick={(event) => {
        if (isPinned) dismiss();
        else show(event, item, true);
      }}>
      <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
        stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M7 3h10v2l-1.5 1v5l3.5 3.5V16H5v-1.5L8.5 11V6L7 5zM12 16v6" />
      </svg>
    </button>;
  }

  return <div className="layer-list">
    {wildfires && <div className="status-layer-row wildfire-status-row"
      {...hoverEvents(itemsById.get("wildfires"))}
      onFocus={(event) => show(event, itemsById.get("wildfires"))} onBlur={closeLater}>
      <div>
        {wildfires.controls}
        <p className="wildfire-status-summary">{terms(statuses.get("wildfires").sourceSummary)}
          <StatusMark status={statuses.get("wildfires").badge} pill />
        </p>
      </div>
      {detailToggle(itemsById.get("wildfires"))}
    </div>}
    {groups.map(([group, items]) => (
      <section key={group} className="layer-group">
        <h3>{group}</h3>
        {items.map((item) => {
          const status = displayStatus(item);
          const reference = references[item.id];
          const isSelected = reference ? reference.enabled : selected === item.id;
          const description = [status.sourceSummary, status.badge?.label, statusDate(status.history?.through) && "Saved through " + statusDate(status.history.through)]
            .filter(Boolean).join(". ");
          return <div key={item.id} className={"status-layer-row" + (reference ? " reference-layer" : "")}
            {...hoverEvents(item)}
            onBlur={(event) => {
              if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) closeLater();
            }}>
            <button type="button" className={"layer-button" + (isSelected ? " selected" : "")}
              role={reference ? "switch" : undefined} aria-checked={reference?.enabled}
              aria-pressed={!reference && item.kind ? isSelected : undefined} aria-disabled={!item.kind || undefined}
              aria-label={item.title} aria-description={description || undefined}
              onFocus={(event) => show(event, item)} onClick={(event) => {
                if (item.id === "osm" && !status.ready) show(event, item, true);
                else if (item.id === "osm" && !osmDetails.some(([key]) => reference[key])) {
                  updateReference("osm", { ...osmDefaults, enabled: true });
                } else if (reference) updateReference(item.id, { enabled: !reference.enabled });
                else if (item.kind) { dismiss(); chooseLayer(item.id); }
                else show(event, item, true);
              }}>
              <LayerRowText item={item} status={status} />
              {reference && <span className="reference-switch" aria-hidden="true" />}
            </button>
            {detailToggle(item)}
          </div>;
        })}
      </section>
    ))}
    {openItem && <LayerGuide key={openItem.id} detail={detail} item={openItem} status={displayStatus(openItem)}
      guide={guideFor(openItem, manifest, archiveId)}
      id={id} activeFrame={selected === openItem.id ? activeFrame : null}
      active={openItem.id === "wildfires" ? wildfires?.active : references[openItem.id]?.enabled ?? (selected === openItem.id)}
      reference={references[openItem.id]} updateReference={updateReference} terrain={terrain} imports={imports}
      prepareEco={prepareEco} regionalPreparation={regionalPreparation} editCalculation={editCalculation}
      dismiss={dismiss} keepOpen={keepOpen} closeLater={closeLater} />}
  </div>;
}
