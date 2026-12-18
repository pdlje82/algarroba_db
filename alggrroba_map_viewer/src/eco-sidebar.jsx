import React, { useEffect, useMemo, useRef, useState } from "react";
import { FieldInspector, InspectorHeading, ProcessingGuide, useLayerInventory } from "./layer-guide.jsx";
import { guideFor } from "./layer-descriptions.js";
import { jobForLayer, pilots, readPreferences, storePreferences } from "./eco.js";
import { coveragePercent } from "./timeline.js";
import { treeCoverage } from "./calculated-layers.js";
import { TreeCoverage } from "./tree-coverage.jsx";
import { DynamicsInventory, DynamicsProgress } from "./dynamics-coverage.jsx";
import { observationFrameText } from "./regional-ndvi.js";

import { DRY } from "./history-view.jsx";
import { fieldCatalogue, matchesLayer, migrateLibrary } from "./field-library.js";
import { FireStudy, GadorInspector, gadorLayers } from "./field-events.jsx";
import { osmDetails, osmDefaults } from "./terrain-osm.js";
import { hintTerms } from "./terms.jsx";
import { usePanelDocks } from "./panel-dock.jsx";
import { ResultStyle, subtitle } from "./result-controls.jsx";
import { resultItems } from "./result-layers.js";

const libraryKey = "algarroba.field-library.v1";
const listsKey = "algarroba.layer-lists.v1";
const paths = {
  land: "M2 19 9 5l5 8 3-5 5 11H2Zm4-8 3 2 3-2",
  water: "M12 2C10 6 4 11 4 15a8 8 0 0 0 16 0c0-4-6-9-8-13ZM8 15q0 3 4 4",
  veg: "M20 3C10 2 4 6 4 13a7 7 0 0 0 7 7C19 20 21 11 20 3ZM2 22 15 9",
  open: "m9 6 6 6-6 6",
  panel: "M3 4h18v16H3zM9 4v16",
  tune: "M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10M7 4h4v4H7zm6 6h4v4h-4zm-6 6h4v4H7z",
  star: "m12 2 3 6.5 7 .9-5.1 5 .9 7-5.8-3.3-5.8 3.3.9-7L2 9.4l7-.9Z",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 11v5m0-9v.4",
  explore: "M4 19V5l5 2 6-2 5 2v13l-5-2-6 2-5-1ZM9 7v13m6-15v13",
  trees: "M12 2 5 12h3l-5 6h18l-5-6h3L12 2Zm0 16v4",
  fires: "M8 21c-6-4-4-9 0-13 0 2 1 4 2 4 2-4 3-7 1-10 10 5 12 16 5 19 1-4-1-6-3-7 0 4-4 4-3 7Z",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6",
  analyse: "M4 19h16M6 15v-4m6 4V4m6 11V8",
  layers: "m2 8 10-5 10 5-10 5L2 8Zm0 4 10 5 10-5M2 16l10 5 10-5",
  prepare: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  compare: "M3 4h18v16H3Zm9 0v16",
  locate: "M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM12 1v6m0 10v6M1 12h6m10 0h6",
};

export function Icon({ name }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]} /></svg>;
}

function RegionStatus({ manifest, fire, selected, activeFrame, items, terrain, chooseLayer, regionalPreparation, dynamicsStatus }) {
  if (!manifest.regional) return null;
  const moisture = items.get(selected)?.regionalMoisture;
  const tree = treeCoverage(manifest, selected, activeFrame?.year);
  return <div className="regional-coverage">
      <strong>{manifest.regional.ids.length} active · {fire.features.length} {fire.features.length === 1 ? "fire" : "fires"}</strong>
      {tree ? <TreeCoverage info={tree} chooseLayer={chooseLayer}/> : items.get(selected)?.dynamicsScope ?
        <DynamicsInventory region={manifest.regional} layer={items.get(selected)} frame={activeFrame}/> :
        <small>{items.get(selected)?.surveyFootprint ? "Runoff · local Alhama survey only" :
        items.get(selected)?.regionalBase ? "Shared map · selected mainland municipalities" :
        items.get(selected)?.atmosphere ? (items.get(selected).atmosphere.settings.region ? "CERRA · saved region + 1 km surroundings" : "CERRA · selected mainland municipalities") :
        items.get(selected)?.fog ? (items.get(selected).fog.region ? "Fog potential · 30 m region + 1 km surroundings" : "Fog potential · selected mainland municipalities") :
        items.get(selected)?.regional ? (selected.startsWith("eco-rain") ? "Rainfall · selected municipalities" : "Prepared vegetation study") :
        activeFrame?.regionalCoverage ? "Added areas · " + observationFrameText(activeFrame) :
        items.get(selected)?.outside ? "Prepared regional dates only" :
        activeFrame?.historySources ? activeFrame.year + " · " + coveragePercent(activeFrame.coverage) + " of mainland scored" :
        activeFrame?.regionalTree ? "Tree model · saved mainland inputs" :
        activeFrame?.regionalTile ? "Original archive + additional blocks" : "Original archive only on this date"}</small>}
      <DynamicsProgress status={dynamicsStatus ?? manifest.regional.dynamics} selected={!!items.get(selected)?.dynamicsScope}/>
      {!(terrain.status?.dem?.regional ?? manifest.regional.terrain) && <small>3D and slope filters · original terrain only</small>}
      {manifest.regional.municipalities.some(m => !m.proposed) && <small>Selection includes preview-only neighbours outside the approved data area.</small>}
      {moisture ? <small>Moisture · {moisture.checked}/{moisture.dates} dates checked across added areas</small> :
      <details className="region-inventory">
        <summary>Monthly NDVI by municipality</summary>
        <div>{manifest.regional.municipalities.map(m => <div key={m.id}>
          <span>{m.name}</span><small>{!m.proposed ? "Preview" : m.area <= m.overlap ? "Original" : m.complete ? "Ready" :
            m.regionalMonths ? m.regionalMonths + " mo · partial" : m.overlap ? "Partial area" : "Pending"}</small>
        </div>)}</div>
      </details>}
      {!items.get(selected)?.surveyFootprint && <button type="button" onClick={() => regionalPreparation(null, items.get(selected)?.regionalBase
        ? "base-" + items.get(selected).regionalBase : moisture?.job)}>
        <Icon name="prepare" /> {items.get(selected)?.regionalBase ? "Review shared maps" : moisture ? "Prepare regional moisture" : "Prepare missing data"}
      </button>}
    </div>;
}

const fieldIcons = { refs: "layers", restoration:"trees", risk: "fires" };
const workflows = [
  { id: "study", title: "Fire study", source: "Fire recovery · before / after · reference cells" },
  { id: "spells", title: "Dry spells", source: "Daily rainfall · drought · longest dry spell" },
  { id: "lidar", title: "Analyse terrain · 0.5 m", source: "Local terrain · LiDAR · PNOA · hydrology · drainage · runoff paths · barranco · check dams · retention walls" },
];

function addWorkflows(fields, fire, daily) {
  return fields.map(field => {
    if (field.id !== "risk") return field;
    const groups = field.groups.map(group => group.id === "wildfires" && fire ?
      { ...group, items: [...group.items, workflows[0]] } : group);
    if (daily) groups.push({ id: "dry", title: "Dry conditions", items: [workflows[1]] });
    return { ...field, groups };
  });
}

function branchFor(fields, id) {
  for (const field of fields) {
    const group = field.groups.find(g => g.items.some(i => i.id === id));
    if (group) return { field, group };
  }
  return {};
}

function ResultInspector({item,results,active,showPanel,openStudy,editingTerrain,...header}) {
  const guide=guideFor(item);
  const k=item.result, groups=results.groups[k], run=results.visible[k].at(-1) || groups[0]?.selected;
  const status=results.loading ? {tone:"running",label:"Loading"} :
    {tone:run?"ready":"muted",label:subtitle(groups)};
  return <div className="field-detail">
    <InspectorHeading {...header} title={item.title} kind="Analysis result · Overlay" active={active} status={status}
      primary={<button type="button" className="field-link" onClick={()=>openStudy(k,run)}>{run?"Open analysis":"New analysis"}</button>}>
      {guide.use}
    </InspectorHeading>
    <section className="field-block">
      {editingTerrain ? <p>The terrain editor is showing one survey. Its reading guide follows the selected map. Return to Result layers to adjust saved overlays.</p> : !results.loading && <>
        {run ? <label className="event-toggle">Show overlay
          <input type="checkbox" role="switch" checked={active} onChange={()=>results.activate(k,true)}/>
        </label> : <p>Explore the maps below. Save a polygon in Probes &amp; Regions and run a new analysis to add your first result.</p>}
        <ResultStyle kind={k} results={results}/>
      </>}
      {(results.errors.index || results.errors[k]) && <p role="status">{results.errors.index || results.errors[k]}</p>}
    </section>
    <section className="field-block">
      {run && <><h3>{run.name} · {run.metres} m</h3>
        <p>{k==="fog" ? run.first.replace("T"," ") + " – " + run.last.replace("T"," ") + " UTC" :
          (100*run.covered/run.cells).toFixed(1)+"% surveyed"}</p>
        <p>Local scale uses the focused region for all visible regions. Custom keeps the same limits between studies. Only the colours change.</p></>}
      <button type="button" className="field-link" onClick={()=>{results.select(k);showPanel("results");}}>
        Result layers · Regions &amp; comparisons →
      </button>
      <ProcessingGuide item={item} guide={guide}/>
    </section>
  </div>;
}

export function FieldLibrary(props) {
  const { groups, selected, activeFrame, references, updateReference, manifest, archiveId, terrain, fire, gador,
    wildfires, eventId, chooseLayer, selectEvent, zoom, compareFire, fireDay, showPanel, analyze, prepare,
    regionalPreparation, symbols, legend, preview } = props;
  const { itemsById, displayStatus, imports } = useLayerInventory({ groups, selected, activeFrame, terrain,
    manifest, archiveId, wildfires: wildfires && { features: fire.parts ? fire.features : undefined } });
  // Keep the search and catalogue independent of the playback clock.
  const items = useMemo(() => [...itemsById.values(), ...gadorLayers(gador), ...resultItems, workflows[2]], [itemsById, gador.settings, gador.change]);
  const fields = useMemo(() => addWorkflows(fieldCatalogue(items, eventId),
    itemsById.has("wildfires"), itemsById.has("eco-rain-daily")), [items, itemsById, eventId]);
  const [saved, setSaved] = useState(() => readPreferences(libraryKey));
  const { layers, details, single } = usePanelDocks(saved, save, props.tool);
  const [legacy] = useState(() => readPreferences(listsKey));
  const [saveError, setSaveError] = useState(false);
  const [query, setQuery] = useState("");
  const [topic, setTopic] = useState("");
  const [availability, setAvailability] = useState("");
  const [customize, setCustomize] = useState(false);
  const [hideLayers, setCollapsed] = useState(() => window.matchMedia("(orientation: landscape) and (max-width: 960px)").matches);
  const [hideDetails, setClosed] = useState(() => window.matchMedia("(max-width: 610px), (orientation: landscape) and (max-width: 960px)").matches);
  const collapsed = hideLayers || layers.folded || (single && details.front && !hideDetails && !details.folded);
  const closed = hideDetails || details.folded || (single && layers.front && !hideLayers && !layers.folded);
  const [pinned, setPinned] = useState(false);
  const [inspected, setInspected] = useState(selected);
  const [hover, setHover] = useState(null);
  const [branches, setBranches] = useState(() => {
    const { field, group } = branchFor(fields, selected);
    return field ? { ...saved.branches, [field.id]: true, ["group-" + group.id]: true } : saved.branches || {};
  });
  const timer = useRef();
  const panel = useRef(null);
  const all = !saved.mine || customize;
  const included = useMemo(() => {
    const list = migrateLibrary(saved.reset ? {} : legacy, items).included;
    for (const [id, checked] of Object.entries(saved.choices || {})) {
      if (checked) list.add(id);
      else list.delete(id);
    }
    return list;
  }, [items, saved.reset, saved.choices, legacy]);
  const lookup = id => itemsById.get(id) || items.find(i => i.id === id);
  const current = lookup(hover) || lookup(inspected) || lookup(selected);
  const isOverlay = i => !!i.result || i.id === "wildfires" || i.id.startsWith("gador-") || i.group === "Reference maps";
  const visible = i => i.result ? !props.editingTerrain && props.results.enabled.includes(i.result) :
    i.id === "lidar" ? props.tool === "lidar" : i.id === "wildfires" ? fire.enabled : references[i.id]?.enabled ?? i.enabled ?? selected === i.id;
  const status = i => i.result ? {ready:!!props.results.groups[i.result].length, sourceSummary:i.source} :
    itemsById.has(i.id) ? displayStatus(i) : null;
  const total = fields.flatMap(f => f.groups.flatMap(g => g.items));
  const filtering = !!(query.trim() || availability || topic);
  const searched = useMemo(() => fields.filter(f => !topic || topic === f.id).map(f => ({
    ...f, groups: f.groups.map(g => ({ ...g, items: g.items.filter(i => (all || included.has(i.id)) &&
      (!query.trim() || matchesLayer(i, query, f.title, g.title))) })),
  })), [fields, all, included, query, topic]);
  const shown = searched.map(f => ({
    ...f, groups: f.groups.map(g => !availability ? g : { ...g, items: g.items.filter(i =>
      (availability === "ready") === !!(status(i)?.ready ?? (workflows.includes(i) || i.toggle))) }).filter(g => g.items.length),
  })).filter(f => f.groups.length);
  function save(changes) {
    const next = { ...saved, ...changes };
    setSaved(next);
    setSaveError(!storePreferences(next, libraryKey));
  }
  function star(id) {
    save({ choices: { ...saved.choices, [id]: !included.has(id) } });
  }
  function expand(key) {
    const next = { ...branches, [key]: !branches[key] };
    setBranches(next);
    save({ branches: next });
  }
  function resetFilters() { setQuery(""); setAvailability(""); setTopic(""); }
  function inspectLayer(id, pin = true) {
    clearTimeout(timer.current);
    setHover(null);
    setPinned(pin);
    setInspected(id);
    details.activate();
    setClosed(false);
    panel.current?.scrollTo(0, 0);
  }
  function closeDetails() {
    clearTimeout(timer.current);
    setClosed(true);
    setPinned(false);
    setHover(null);
  }
  function openItem(i, toggle = true) {
    if (i.id === "lidar") { showPanel("lidar"); return; }
    if (i.id === "spells") { analyze(DRY); return; }
    if (i.id === "study") {
      inspectLayer("wildfires");
      return;
    }
    inspectLayer(i.id, !toggle || isOverlay(i));
    if (!toggle) return;
    if (i.result) {
      if (!props.results.groups[i.result].length) return;
      if (props.editingTerrain) showPanel("results");
      const alreadyEnabled = props.results.enabled.includes(i.result);
      props.results.activate(i.result,!(props.editingTerrain && alreadyEnabled));
      return;
    }
    if (i.id === "wildfires") fire.toggle(!fire.enabled);
    else if (i.toggle) i.toggle();
    else if (references[i.id]) {
      if (i.id === "osm" && !status(i).ready) return;
      if (i.id === "osm" && !osmDetails.some(([key]) => references.osm[key])) {
        updateReference("osm", { ...osmDefaults, enabled: true });
      } else if (i.kind) updateReference(i.id, { enabled: !references[i.id].enabled });
    } else if (!isOverlay(i) && i.kind && i.frames?.length && (selected !== i.id || props.fireComparison)) chooseLayer(i.id);
  }
  useEffect(() => {
    clearTimeout(timer.current);
    setHover(null);
    setInspected(previous => previous === "wildfires" || (pinned && lookup(previous)?.result) ? previous : selected);
    const { field, group } = branchFor(fields, selected);
    if (field) setBranches(prev => ({ ...prev, [field.id]: true, ["group-" + group.id]: true }));
  }, [selected]);
  useEffect(() => {
    const request = props.fieldRequest;
    if (!request) return;
    const item = lookup(request.id);
    if (!item) return;
    inspectLayer(item.id);
    if (item.toggle && !visible(item)) item.toggle();
    if (item.id === "wildfires" && !fire.enabled) fire.toggle(true);
    if (!isOverlay(item) && item.frames?.length && selected !== item.id) chooseLayer(item.id);
  },[props.fieldRequest]);
  useEffect(() => {
    if (!gador.selection?.fromMap) return;
    const record = gador.records.find(r => r.properties.id === gador.selection.id);
    if (record) inspectLayer("gador-" + record.properties.group);
  }, [gador.selection]);
  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    if (!pinned || closed) return;
    function dismiss(event) {
      if (event.key === "Escape" && !event.defaultPrevented && !document.querySelector("dialog[open], [role=dialog]")) closeDetails();
    }
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [pinned, closed]);
  React.useLayoutEffect(() => {
    panel.current?.scrollTo(0, 0);
  }, [current?.id]);
  function previewItem(i, event) {
    if (closed || pinned || single || event.pointerType !== "mouse" || customize || workflows.includes(i)) return;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setHover(i.id), 480);
  }
  function leave() {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setHover(null), 550);
  }
  function renderRow(i) {
    const overlay = isOverlay(i);
    const workflow = workflows.includes(i);
    const active = visible(i);
    const state = status(i);
    const badge = state?.badge;
    const selected = current?.id === i.id && !closed;
    const text = [state?.sourceSummary, badge?.label].filter(Boolean).join(" · ");
    const alert = ["running","warning","failed"].includes(badge?.tone);
    return <div key={i.id} className="field-row" data-layer-id={i.id} data-inspected={selected} data-active={active}
      onPointerEnter={e => previewItem(i, e)} onPointerLeave={leave}
      onFocus={e => {
        if (e.target.matches(":focus-visible") && !closed && !pinned && !customize && !workflow) {
          clearTimeout(timer.current);
          setHover(i.id);
        }
      }} onBlur={leave}>
      {customize && <button className="field-star" aria-label={"Include " + i.title + " in My layers"}
        title={included.has(i.id) ? "Remove from My layers" : "Add to My layers"} aria-pressed={included.has(i.id)}
        onClick={() => star(i.id)}><Icon name="star" /></button>}
      <button type="button" className={"layer-button" + (active ? " selected" : "")}
        role={overlay ? "switch" : undefined} aria-checked={overlay ? active : undefined}
        aria-pressed={workflow || overlay ? undefined : active} aria-label={i.title}
        aria-description={text || undefined} onClick={() => openItem(i)}>
        {workflow ? <Icon name="analyse" /> : overlay ? <span className="field-switch" /> : <span className="field-radio" />}
        <span className="field-row-name">{hintTerms(i.title)}
          {i.result && <small>Result · {props.results.loading ? "Loading" : subtitle(props.results.groups[i.result])}</small>}
          {(alert || (!overlay && !workflow && !i.frames?.length) || active && badge?.tone !== "ready") && badge &&
            <small data-tone={badge.tone}>{badge.label}</small>}
        </span>
        {!overlay && !workflow && badge && <span className="field-state" data-tone={badge.tone} title={text} />}
      </button>
      {!workflow && <button type="button" className="field-info" aria-label={"Inspect " + i.title}
        aria-controls="layer-inspector" title="Pin layer details without changing the map" aria-pressed={pinned && selected}
        onClick={() => openItem(i, false)}><Icon name="info" /></button>}
    </div>;
  }
  function renderGroup(group) {
    if (group.id === "refs") return group.items.map(renderRow);
    const key = "group-" + group.id;
    const open = filtering || !!branches[key];
    return <div className="field-group" key={key}>
      <button className="field-group-title" aria-expanded={open} aria-label={group.title}
        onClick={() => expand(key)} disabled={filtering}>
        <Icon name="open" />{group.title}
        <small>{!open && group.items.some(visible) && <i />}{group.items.length}</small>
      </button>
      {open && group.items.map(renderRow)}
    </div>;
  }
  function renderField(field) {
    const open = filtering || !!branches[field.id];
    const live = field.groups.some(g => g.items.some(visible));
    return <section key={field.id} className="library-field" data-field={field.id}>
      <button className="field-title" aria-label={field.title} aria-expanded={open}
        disabled={filtering} onClick={() => expand(field.id)}>
        <span><Icon name={fieldIcons[field.id] || field.id} /></span>
        {field.number && <b>{field.number}</b>}{field.title}
        {live && !open && <i title="Visible on the map" />}<Icon name="open" />
      </button>
      {open && <div className="field-children">{field.groups.map(renderGroup)}</div>}
    </section>;
  }
  const header = current && {
    moveHandle: details.dock === "right" && details.handle,
    field: branchFor(fields, current.id).field, item: current,
    starred: included.has(current.id), onStar: () => star(current.id), inspectLayer,
    onClose: closeDetails, pinned, togglePin: () => inspectLayer(current.id, !pinned),
  };
  const prepareEco = id => itemsById.get(id)?.dynamicsScope ?
    regionalPreparation(null, "monthly") : itemsById.get(id)?.regional
    ? regionalPreparation(null, id.startsWith("eco-rain") ? "rain" : "structure") : prepare(jobForLayer(id));
  const openAnalysis = () => showPanel("fields");
  return <>
    <aside className="sidebar field-library" aria-label="Map layers" data-collapsed={collapsed} data-dock={layers.dock}>
      {collapsed ? <>{layers.handle}<button className="field-reopen" onClick={() => { layers.activate(); setCollapsed(false); }} aria-expanded="false">
        <Icon name="layers" />Map layers</button></> : <>
        <div className="library-top">
          <div className="library-heading">
            {layers.handle}
            <h2>Map layers</h2>
            <button aria-pressed={customize} onClick={() => setCustomize(!customize)}>
              <Icon name="tune"/>{customize ? "Done" : "Customize"}
            </button>
            <button title="Collapse map layers" aria-label="Collapse map layers" onClick={() => setCollapsed(true)}><Icon name="panel"/></button>
          </div>
          <label className="field-search">
            <Icon name="search" />
            <input type="search" aria-label="Search layers" placeholder="Find a layer or source"
              value={query} onChange={e => setQuery(e.target.value)}/>
          </label>
          <div className="library-modes">
            <button aria-label="All layers" aria-pressed={all} onClick={() => save({ mine: false })}>
              All layers <small>{total.length}</small></button>
            <button aria-label="My layers" aria-pressed={!all} onClick={() => { setCustomize(false); save({ mine: true }); }}>
              My layers <small>{total.filter(i => included.has(i.id)).length}</small></button>
          </div>
        </div>
        <div className="library-scroll">
          {preview}
          {(customize || filtering) && <div className="library-preferences">
            {customize && <div>Star entries to keep in My layers.
              <button onClick={() => save({ choices: {}, reset: true })}>Restore defaults</button></div>}
            <div className="eco-pair">
              <select aria-label="Layer field" value={topic} onChange={e => setTopic(e.target.value)}>
                <option value="">All fields</option>
                {fields.map(f => <option key={f.id} value={f.id}>{f.title}</option>)}
              </select>
              <select aria-label="Layer availability" value={availability} onChange={e => setAvailability(e.target.value)}>
                <option value="">Any status</option><option value="ready">Ready</option><option value="missing">To prepare</option>
              </select>
            </div>
            {filtering && <button onClick={resetFilters}>Clear filters</button>}
          </div>}
          {saveError && <p role="alert">Your browser could only keep changes for this session.</p>}
          {!filtering && !customize && <div className="result-library">
            <button type="button" className="res-heading" aria-pressed={props.tool==="results"} onClick={()=>showPanel("results")}>
              <Icon name="layers"/>Result layers<Icon name="open"/>
            </button>
          </div>}
          {shown.map(renderField)}
          {!shown.length && <p className="library-empty">{all ? "No matching layers." : "No matches in My layers. Open All layers or customize your list."}</p>}
          {!filtering && <div className="field-key" aria-label="Layer controls">
            <span><i className="field-radio"/>Main map</span>
            <span><i className="field-switch"/>Overlay</span>
            <span><Icon name="analyse"/>Analysis</span>
          </div>}
          {manifest.regional && <details className="field-extra">
            <summary>{manifest.regional.ids.length} municipalities · Coverage</summary>
            <RegionStatus {...props} items={itemsById} />
          </details>}
          {symbols}
          {legend && <details className="field-extra"><summary>Legend, sources &amp; downloads</summary>{legend}</details>}
        </div>
        <div className="eco-pair eco-sidebar-actions">
          <button type="button" onClick={openAnalysis}><Icon name="analyse" />Open analysis</button>
          <button type="button" onClick={() => prepare()}><Icon name="prepare" />Prepare analysis</button>
        </div>
      </>}
    </aside>
    <aside className="field-inspector" id="layer-inspector" aria-label="Layer details" data-dock={details.dock}
      data-collapsed={closed || !current} onPointerEnter={() => clearTimeout(timer.current)}
      onPointerLeave={leave} onPointerDown={() => { if (hover) { setInspected(hover); setHover(null); } }}>
      {closed || !current ? <>{details.handle}<button className="field-reopen" onClick={() => inspectLayer(selected)}
        aria-expanded="false"><Icon name="info"/>Layer details</button></> : <>
        <div className="detail-scroll" ref={panel}>
        {current.result ? <ResultInspector key={current.id} {...header} results={props.results} active={visible(current)}
          showPanel={showPanel} openStudy={props.openStudy} editingTerrain={props.editingTerrain}/> :
        current.id.startsWith("gador-") ? <GadorInspector key={current.id} {...header} model={gador} /> :
        <FieldInspector key={current.id} {...header} status={status(current)} eventId={eventId} monthlyView={props.monthlyView}
          activeFrame={selected === current.id ? activeFrame : null} active={visible(current)}
          reference={references[current.id]} updateReference={updateReference} terrain={terrain}
          manifest={manifest} imports={imports} prepareEco={prepareEco} wildfires={fire}
          fogPrepare={props.fogPrepare} fogProfile={() => { openItem(current); showPanel(current.atmosphere ? "atmosphere" : "fog"); }}
          regionalPreparation={regionalPreparation} editCalculation={id => showPanel("model", id)} analyze={analyze}>
          {["elevation","hillshade","relief","slope","aspect","runoff","watercourses"].includes(current.id) &&
            <button type="button" className="field-show-map" onClick={()=>showPanel("lidar")}>Local terrain &amp; drainage · 0.5 m</button>}
          {current.id === "wildfires" && <FireStudy fire={fire} day={fireDay}
            eventId={eventId} selectEvent={selectEvent} zoom={zoom} compareFire={compareFire}
            regionalPreparation={regionalPreparation} manifest={manifest} chooseLayer={chooseLayer}
            items={itemsById} inspectLayer={inspectLayer}/>}
          {!isOverlay(current) && selected !== current.id && !!current.frames?.length &&
            <button className="field-show-map" onClick={() => openItem(current)}>Show on map</button>}
          {current.surveyFootprint && !current.outside &&
            <button type="button" className="field-action" onClick={() => {
              openItem(current);
              zoom({ geometry: current.surveyFootprint });
            }}>Zoom to runoff map</button>}
          {current.id === "ndvi-monthly-fused" && itemsById.has("ndmi") &&
            <button className="field-link" onClick={() => inspectLayer("ndmi")}>Inspect vegetation moisture →</button>}
          {current.id === "eco-score" && <div className="eco-pilots">
            {pilots.map(id => {
              const feature = fire.features.find(item => item.id === id);
              return feature && <button type="button" key={id} onClick={() => zoom(feature)} title={feature.properties.name}>
                Zoom to {id.startsWith("terque") ? "Terque" : "Alhama"}
              </button>;
            })}
          </div>}
        </FieldInspector>}
        </div>
        {details.dock === "bottom" && <div className="detail-navigation">
          {details.handle}
          <button aria-label="Collapse details" onClick={closeDetails}>×</button>
        </div>}
      </>}
    </aside>
  </>;
}
