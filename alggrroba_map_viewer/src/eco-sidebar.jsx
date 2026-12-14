import React, { useEffect, useMemo, useRef, useState } from "react";
import { LayerList } from "./layer-guide.jsx";
import { details, filterCatalogue, jobForLayer, pilots, tasks } from "./eco.js";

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

export function TaskSidebar({ task, changeTask, showPanel, prepare, eventId, selectEvent, fire, zoom, symbols, compareFire, ...props }) {
  const [catalogue, setCatalogue] = useState(false);
  const [query, setQuery] = useState("");
  const [topic, setTopic] = useState("");
  const [availability, setAvailability] = useState("");
  const search = useRef(null);
  const { groups, selected, wildfires, chooseLayer, manifest } = props;
  const items = useMemo(() => new Map(groups.flatMap(([, layers]) => layers.map(item => [item.id, item]))), [groups]);
  const inTask = useMemo(() => {
    const rows = tasks[task].map(([group, ids]) => [group, ids.map(id => items.get(id)).filter(item => item?.frames?.length)]);
    if (!rows.some(([, layers]) => layers.some(item => item.id === selected)) &&
        !(task === "explore" && details.includes(selected)) && items.has(selected)) {
      rows.unshift(["Also showing", [items.get(selected)]]);
    }
    return rows.filter(([, layers]) => layers.length);
  }, [task, items, selected]);
  const available = useMemo(() => filterCatalogue(groups, query, topic, availability), [groups, query, topic, availability]);
  const overlayGroups = useMemo(() => groups.filter(([name]) => name === "Reference maps"), [groups]);
  const observations = useMemo(() => [["Observations", details.map(id => items.get(id)).filter(Boolean)]], [items]);
  const layerProps = { ...props, wildfires: null, prepareEco: id => prepare(jobForLayer(id)) };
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
          <Icon name={key} />{{ explore: "Explore", trees: "Trees", fires: "Fire recovery" }[key]}
        </button>)}
      </nav>
    </div>
    <details className="eco-section eco-overlays" open>
      <summary><Icon name="layers" />Overlays</summary>
      <LayerList {...props} groups={overlayGroups} wildfires={wildfires} />
      {symbols}
    </details>
    {catalogue ? <div className="eco-catalogue" onKeyDown={e => {
      if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector(".layer-status-card")) setCatalogue(false);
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
      {!available.length && <p>No matching layers. Try other filters.</p>}
      <LayerList {...layerProps} groups={available} chooseLayer={id => { chooseLayer(id); setCatalogue(false); }} />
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
        <div className="eco-pair">
          <button type="button" onClick={() => showPanel("overview")}>Recovery chart</button>
          <button type="button" disabled={!event} onClick={compareFire}>Before / after</button>
        </div>
      </section>}
      {task === "trees" && <>
        <div className="eco-pair eco-tree-actions">
          <button type="button" onClick={() => showPanel("model")}><Icon name="trees" />Tree model</button>
          <button type="button" onClick={() => showPanel("review")}>Review samples</button>
        </div>
        <div className="eco-pilots">
          <small>Focus on a pilot</small>
          {pilots.map(id => {
            const feature = fire.features.find(item => item.id === id);
            return feature && <button type="button" key={id} onClick={() => zoom(feature)} title={feature.properties.name}>
              {id.startsWith("terque") ? "Terque" : "Alhama"}
            </button>;
          })}
        </div>
        {selected === "eco-score" && <p className="eco-pending">Only cells with dated structural evidence receive scores. Blank areas have insufficient data.</p>}
      </>}
      {task === "explore" ? <>
        <LayerList {...layerProps} groups={inTask.filter(([g]) => g === "Landscape" || g === "Also showing")} />
        <details className="eco-section eco-details" open={details.includes(selected)}>
          <summary>Detailed observations <span>{observations[0][1].length}</span></summary>
          <LayerList {...layerProps} groups={observations} />
        </details>
        <LayerList {...layerProps} groups={inTask.filter(([g]) => g !== "Landscape" && g !== "Also showing")} />
      </> : <LayerList {...layerProps} groups={inTask} />}
      {!items.get(task === "trees" ? "eco-score" : "eco-annual")?.frames?.length && <div className="eco-pending">
        {task === "trees" ? "Prepare canopy and height data to build the tree assessment."
          : "Build annual indicators and fire histories from saved monthly observations."}
      </div>}
    </>}
    <div className="eco-pair eco-sidebar-actions">
      <button type="button" onClick={() => showPanel("overview")}><Icon name="analyse" />Open analysis</button>
      <button type="button" onClick={() => prepare()}><Icon name="prepare" />Prepare analysis</button>
    </div>
  </>;
}
