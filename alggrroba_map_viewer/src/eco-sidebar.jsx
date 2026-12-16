import React, { useEffect, useMemo, useRef, useState } from "react";
import { LayerList } from "./layer-guide.jsx";
import { filterCatalogue, jobForLayer, pilots, readPreferences, storePreferences, taskLayers, taskNames, tasks } from "./eco.js";
import { coveragePercent } from "./timeline.js";
import { treeCoverage } from "./calculated-layers.js";
import { TreeCoverage } from "./tree-coverage.jsx";
import { DynamicsInventory, DynamicsProgress } from "./dynamics-coverage.jsx";
import { observationFrameText } from "./regional-ndvi.js";

const listsKey = "algarroba.layer-lists.v1";
const paths = {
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

export function TaskSidebar({ task, changeTask, showPanel, prepare, eventId, selectEvent, fire, zoom, symbols, restoration, compareFire, regionalPreparation, ...props }) {
  const [catalogue, setCatalogue] = useState(false);
  const [query, setQuery] = useState("");
  const [topic, setTopic] = useState("");
  const [availability, setAvailability] = useState("");
  const [lists, setLists] = useState(() => readPreferences(listsKey));
  const [saveError, setSaveError] = useState(false);
  const search = useRef(null);
  const openGuide = useRef(null);
  const { groups, selected, wildfires, chooseLayer, manifest, dynamicsStatus } = props;
  const tree = treeCoverage(manifest, selected, props.activeFrame?.year);
  const items = useMemo(() => new Map(groups.flatMap(([, layers]) => layers.map(item => [item.id, item]))), [groups]);
  const { groups: inTask, observations, included, defaults } = useMemo(
    () => taskLayers(task, items, eventId, lists[task]), [task, items, eventId, lists]);
  const listName = taskNames[task];
  const moisture = items.get(selected)?.regionalMoisture;
  function saveList(choices) {
    const next = { ...lists, [task]: choices };
    setLists(next);
    setSaveError(!storePreferences(next, listsKey));
  }
  function includeLayer(id, checked) {
    const choices = { ...lists[task] };
    if (checked === defaults.has(id)) delete choices[id];
    else choices[id] = checked;
    saveList(choices);
  }
  const available = useMemo(() => filterCatalogue(groups, query, topic, availability), [groups, query, topic, availability]);
  const overlayGroups = useMemo(() => groups.filter(([name]) => name === "Reference maps"), [groups]);
  const layerProps = { ...props, openGuide, wildfires: null, regionalPreparation,
    editCalculation: id => showPanel("model", id),
    prepareEco: id => items.get(id)?.dynamicsScope ?
    regionalPreparation(null, "monthly") : items.get(id)?.regional
    ? regionalPreparation(null, id.startsWith("eco-rain") ? "rain" : "structure") : prepare(jobForLayer(id)) };
  const study = manifest.eco?.fires?.[eventId];
  const event = fire.features.find(item => item.id === eventId);
  useEffect(() => { if (catalogue) search.current?.focus(); }, [catalogue]);
  return <>
    <div className="eco-sidebar-top">
      <div className="eco-titlebar"><h2>Map layers</h2>
        <button type="button" className="eco-quiet" aria-pressed={catalogue} onClick={() => setCatalogue(!catalogue)}>
          <Icon name="search" /> All layers
        </button>
      </div>
      <nav className="eco-tabs" aria-label="Map tasks" role="tablist">
        {Object.keys(tasks).map(key => <button key={key} type="button" role="tab" aria-selected={!catalogue && task === key}
          onClick={() => { setCatalogue(false); changeTask(key); }}>
          <Icon name={key} />{taskNames[key]}
        </button>)}
      </nav>
    </div>
    {manifest.regional && <div className="regional-coverage">
      <strong>{manifest.regional.ids.length} active · {fire.features.length} {fire.features.length === 1 ? "fire" : "fires"}</strong>
      {tree ? <TreeCoverage info={tree} chooseLayer={chooseLayer}/> : items.get(selected)?.dynamicsScope ?
        <DynamicsInventory region={manifest.regional} layer={items.get(selected)} frame={props.activeFrame}/> :
        <small>{items.get(selected)?.regional ? (selected.startsWith("eco-rain") ? "Rainfall · selected municipalities" : "Prepared vegetation study") :
        props.activeFrame?.regionalCoverage ? "Added areas · " + observationFrameText(props.activeFrame) :
        items.get(selected)?.outside ? "Prepared regional dates only" :
        props.activeFrame?.historySources ? props.activeFrame.year + " · " + coveragePercent(props.activeFrame.coverage) + " of mainland scored" :
        props.activeFrame?.regionalTree ? "Tree model · saved mainland inputs" :
        props.activeFrame?.regionalTile ? "Original archive + additional blocks" : "Original archive only on this date"}</small>}
      <DynamicsProgress status={dynamicsStatus ?? manifest.regional.dynamics} selected={!!items.get(selected)?.dynamicsScope}/>
      {!(props.terrain.status?.dem?.regional ?? manifest.regional.terrain) && <small>3D and slope filters · original terrain only</small>}
      {manifest.regional.municipalities.some(m => !m.proposed) && <small>Selection includes preview-only neighbours outside the approved data area.</small>}
      {moisture ? <small>Moisture · {moisture.checked}/{moisture.dates} dates checked across added areas</small> :
      <details className="region-inventory">
        <summary>Monthly NDVI by municipality</summary>
        <div>{manifest.regional.municipalities.map(m => <div key={m.id}>
          <span>{m.name}</span><small>{!m.proposed ? "Preview" : m.area <= m.overlap ? "Original" : m.complete ? "Ready" :
            m.regionalMonths ? m.regionalMonths + " mo · partial" : m.overlap ? "Partial area" : "Pending"}</small>
        </div>)}</div>
      </details>}
      <button type="button" onClick={() => regionalPreparation(null, moisture?.job)}>
        <Icon name="prepare" /> {moisture ? "Prepare regional moisture" : "Prepare missing data"}
      </button>
    </div>}
    <details className="eco-section eco-overlays" open>
      <summary><Icon name="layers" />Overlays</summary>
      <LayerList {...props} groups={overlayGroups} openGuide={openGuide}
        wildfires={wildfires && { ...wildfires, features: fire.parts ? fire.features : undefined }} />
      {restoration}
      {symbols}
    </details>
    {catalogue ? <div className="eco-catalogue" onKeyDown={e => {
      if (e.key !== "Escape" || e.defaultPrevented || document.querySelector(".layer-status-card")) return;
      if (e.target === search.current && query) return; // Let the search field clear first.
      setCatalogue(false);
    }}>
      <div className="eco-line"><strong>All layers</strong><button type="button" onClick={() => setCatalogue(false)} aria-label="Close catalogue">×</button></div>
      <input type="search" aria-label="Search layers" placeholder="Search title, source, resolution…" ref={search}
        value={query} onChange={event => setQuery(event.target.value)} />
      <div className="eco-pair">
        <select value={topic} aria-label="Layer topic" onChange={event => setTopic(event.target.value)}>
          <option value="">All topics</option>
          {groups.map(([name]) => name !== "Reference maps" && <option key={name}>{name}</option>)}
        </select>
        <select value={availability} aria-label="Layer availability" onChange={event => setAvailability(event.target.value)}>
          <option value="">Any status</option><option value="ready">Ready</option><option value="missing">To prepare</option>
        </select>
      </div>
      <div className="catalogue-list-settings">
        <div className="eco-line">
          <strong>{listName} · {included.size}</strong>
          <button type="button" disabled={!Object.keys(lists[task] || {}).length}
            onClick={() => saveList({})} title={"Restore the default " + listName + " list"}>Restore defaults</button>
        </div>
        <p>Check layers to keep them in {listName}. Click a name to show its map.</p>
        {saveError && <p role="alert">This browser could not save your list. Changes apply for this session.</p>}
      </div>
      {!available.length && <p>No matching layers. Try other filters.</p>}
      <LayerList {...layerProps} groups={available} shortcuts={{ listName, included, includeLayer }} />
    </div> : <>
      {task === "fires" && <section className="eco-fire-select">
        <label>Fire study
          <select aria-label="Fire study" value={eventId} onChange={e => selectEvent(e.target.value)}>
            {fire.features.slice().reverse().map(({ id, properties }) => <option key={id} value={id}>
              {properties.start || properties.visibleFrom} · {properties.name}
            </option>)}
          </select>
        </label>
        {event && <div className="eco-line">
          <small>{study?.pilot ? "Detailed pilot" : "Fire perimeter"} · {Math.round(event.properties.studyAreaHa ?? 0).toLocaleString("en-GB")} ha</small>
          <button type="button" onClick={() => zoom(event)}><Icon name="locate" />Zoom to fire</button>
        </div>}
        {!event ? <p>No fires in this selection.</p> : <>
          <div className="eco-pair">
            <button type="button" onClick={() => selectEvent(eventId)}>Overview</button>
            {fire.analysis[eventId]?.comparison || !manifest.regional ?
              <button type="button" onClick={compareFire}>Before / after</button> :
              <button type="button" disabled={event.geometry.type === "Point"} onClick={() => regionalPreparation(eventId)}>Prepare pair</button>}
          </div>
          {study ? <>
            <div className="eco-pair">
              <button type="button" disabled={!study.series?.some(r => Number.isFinite(r.recovery))}
                onClick={() => selectEvent(eventId, "Recovery")}>Recovery chart</button>
              <button type="button" disabled={!items.get("eco-controls")?.frames?.length}
                onClick={() => chooseLayer("eco-controls")}>Reference cells</button>
            </div>
            <p className="eco-pending">Saved study footprint · reference cells within 2 km remain fixed across selections.
              {eventId === pilots[1] && " Covers 89.6% of the fire. Both height surveys follow ignition."}
              {eventId === pilots[0] && " Compare 2018 canopy with 2020–21 structure."}</p>
            <button type="button" onClick={() => selectEvent(eventId, "Canopy")}>Vegetation structure</button>
          </> : <p className="eco-pending">Mapped perimeter. Overview uses available rainfall and monthly observations. A matched recovery study is still needed.</p>}
          {manifest.regional && event.geometry.type !== "Point" &&
            <button type="button" onClick={() => regionalPreparation(eventId, "structure")}>Prepare height and canopy</button>}
        </>}
      </section>}
      {task === "trees" && <>
        <p className="eco-pending">Compare dated canopy and height with seasonal greenness. Tree scores are experimental.</p>
        {pilots.some(id => fire.features.some(f => f.id === id)) && <div className="eco-pilots">
          <small>Focus on a pilot</small>
          {pilots.map(id => {
            const feature = fire.features.find(item => item.id === id);
            return feature && <button type="button" key={id} onClick={() => zoom(feature)} title={feature.properties.name}>
              {id.startsWith("terque") ? "Terque" : "Alhama"}
            </button>;
          })}
        </div>}
        {selected === "eco-score" && <p className="eco-pending">Open the layer details and choose Edit model to explore the score or review samples.</p>}
        {selected?.startsWith("eco-history-") && <p className="eco-pending">Blank cells lack enough evidence. Check each year’s sources in the layer details before comparing fires.</p>}
      </>}
      {!included.size && <p className="eco-pending">Open All layers to choose maps for {listName}.</p>}
      {task === "explore" ? <>
        <LayerList {...layerProps} groups={inTask.filter(([g]) => g === "Landscape" || g === "My layers")} />
        {observations.length > 0 && <details className="eco-section eco-details" open={observations.some(item => item.id === selected)}>
          <summary>Detailed observations <span>{observations.length}</span></summary>
          <LayerList {...layerProps} groups={[["Observations", observations]]} />
        </details>}
        <LayerList {...layerProps} groups={inTask.filter(([g]) => g !== "Landscape" && g !== "My layers")} />
      </> : <LayerList {...layerProps} groups={inTask} />}
      {!items.get(task === "trees" ? "eco-score" : "eco-annual")?.frames?.length && <div className="eco-pending">
        {task === "trees" ? "Prepare canopy and height data to build the tree assessment."
          : items.get("eco-annual")?.dynamicsScope ? "Annual maps appear automatically as regional monthly NDVI becomes available."
          : "Build annual indicators and fire histories from saved monthly observations."}
      </div>}
    </>}
    <div className="eco-pair eco-sidebar-actions">
      <button type="button" onClick={() => showPanel("overview")}><Icon name="analyse" />Open analysis</button>
      <button type="button" onClick={() => prepare()}><Icon name="prepare" />Prepare analysis</button>
    </div>
  </>;
}
