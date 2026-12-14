import React, { useEffect, useMemo, useRef, useState } from "react";
import boundariesUrl from "./study-boundaries.json?url";
import { areaText, footprintText, previewData, rangeText, searchKey, selectionStats } from "./study-area.js";
import { StudyMap } from "./study-map.jsx";
import "./study-preview.css";

const endpoint = "/api/study-area";

async function readJson(url, options) {
  const response = await fetch(url, options);
  if (response.status === 404 && url === endpoint) {
    throw new Error("Close the viewer command window and reopen the map viewer to enable the study area preview.");
  }
  if (!response.ok) {
    const details = await response.json().catch(() => null);
    throw new Error(details?.error || "Could not read the study area. Reload the viewer and try again.");
  }
  return response.json();
}

function SavedSelections({ saved, selection, update, load }) {
  const menu = useRef(null);
  const [edit, setEdit] = useState(null);
  const [remove, setRemove] = useState(null);
  const [name, setName] = useState("");
  useEffect(() => {
    function outside(event) {
      if (!menu.current.contains(event.target)) menu.current.open = false;
    }
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, []);
  const clean = name.trim();
  const duplicate = saved.some((entry, i) => i !== edit && entry.name.toLowerCase() === clean.toLowerCase());
  function save(event) {
    event.preventDefault();
    if (!clean || duplicate) return;
    const entries = saved.slice();
    entries[edit] = { name: clean, ids: saved[edit]?.ids ?? selection };
    update(entries);
    setEdit(null);
  }
  function start(index) {
    setRemove(null);
    setEdit(index);
    setName(saved[index]?.name || "");
    menu.current.open = true;
  }
  return <div className="study-saves">
    <details ref={menu} onToggle={event => {
      if (!event.currentTarget.open) { setEdit(null); setRemove(null); }
    }} onKeyDown={event => {
      if (event.key === "Escape" && menu.current.open) {
        event.preventDefault();
        menu.current.open = false;
        menu.current.querySelector("summary").focus();
      }
    }}>
      <summary>Saved selections ({saved.length})</summary>
      <div className="study-popover">
        {edit !== null ? <form onSubmit={save}>
          <label>{edit === saved.length ? "Save current selection" : "Rename selection"}
            <input autoFocus aria-label="Selection name" value={name} onChange={event => setName(event.target.value)}
              placeholder="Selection name" maxLength={60} required />
          </label>
          {duplicate && <p role="alert">This name is already in use.</p>}
          <div className="study-inline"><button type="button" onClick={() => setEdit(null)}>Cancel</button>
            <button type="submit" className="study-primary" disabled={!clean || duplicate}>Save</button></div>
        </form> : <>
          <button disabled={!selection.length} onClick={() => start(saved.length)}>Save current selection…</button>
          {!saved.length && <p>Save your checked municipalities here to load them together later.</p>}
          {saved.map(({ name, ids }, i) => <div key={name} className="study-saved-row">
            {remove === i ? <>
              <span>Delete “{name}”?</span>
              <button onClick={() => setRemove(null)}>Cancel</button>
              <button onClick={() => { update(saved.filter((_, n) => n !== i)); setRemove(null); }}>Delete</button>
            </> : <>
              <button aria-label={"Load " + name} title="Load selection" onClick={() => {
                load(ids);
                menu.current.open = false;
              }}>{name} <small>({ids.length})</small></button>
              <button aria-label={"Rename " + name} onClick={() => start(i)}>Rename</button>
              <button aria-label={"Delete " + name} onClick={() => setRemove(i)}>Delete</button>
            </>}
          </div>)}
        </>}
      </div>
    </details>
  </div>;
}

function Summary({ selected, data }) {
  const { area, overlap, extra, disk, transfer } = selectionStats(selected);
  return <div className="study-totals">
    <div><small>Municipalities</small><strong data-testid="study-count">{selected.length} <span>of {data.items.length}</span></strong></div>
    <div><small>Selected area</small><strong>{areaText(area)}</strong></div>
    <div><small>Inside footprint</small><strong>{data.coverageKnown ? areaText(overlap) : "Unknown"}</strong></div>
    <div><small>Additional area</small><strong>{data.coverageKnown ? areaText(extra) : "Unknown"}</strong></div>
    <div><small>Estimated disk</small><strong>{rangeText(disk)}</strong></div>
    <div><small>Est. download</small><strong>{rangeText(transfer)}</strong></div>
    <p>{!data.coverageKnown ? "Archive boundary changed. Estimates assume no reuse. " :
      data.outline ? "Footprint shows monthly NDVI archive extent. Individual dates may have gaps. " : "No matching monthly NDVI archive found. "}
      Estimates cover additional monthly NDVI since 2008 and its source crops. Temporary files and other layers are extra.</p>
  </div>;
}

function Picker({ data, initial, close }) {
  const map = useRef(null);
  const [selection, setSelection] = useState(initial.selection ?? data.proposal);
  const [saved, setSaved] = useState(initial.saved);
  const [query, setQuery] = useState("");
  const [onlySelected, setOnlySelected] = useState(false);
  const [activeId, setActive] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const queue = useRef(Promise.resolve());
  const ids = useMemo(() => new Set(selection), [selection]);
  const selected = useMemo(() => data.items.filter(item => ids.has(item.id)), [data, ids]);
  const active = data.items.find(item => item.id === activeId);
  const search = searchKey(query);
  const shown = (onlySelected ? selected : data.items).filter(m => m.key.includes(search));
  // Serialize writes so fast consecutive clicks cannot restore an older selection.
  function persist(next, entries = saved) {
    setSelection(next);
    setSaved(entries);
    setSaving(true);
    setError("");
    const write = queue.current.then(() => readJson(endpoint, {
      method: "POST", headers: { "Content-Type": "application/json", "X-Map-Import-Token": initial.token },
      body: JSON.stringify({ selection: next, saved: entries }),
    }));
    const done = write.catch(reason => {
      if (queue.current === done) setError(reason.message);
    }).finally(() => { if (queue.current === done) setSaving(false); });
    queue.current = done;
  }
  function toggle(id) {
    persist(ids.has(id) ? selection.filter(code => code !== id) : [...selection, id]);
  }
  function load(codes) {
    const items = data.items.filter(item => codes.includes(item.id));
    if (items.length !== codes.length) {
      setError("Some saved municipalities are outside this preview. The current selection was kept.");
      return;
    }
    persist(codes);
    setOnlySelected(false);
    setQuery("");
    setActive(null);
    if (items.length) map.current.fit(items);
  }
  return <>
    <div className="study-head">
      <div><h2 id="study-title">Study area <span>Municipalities</span></h2>
        <p>Done applies the selection to maps and charts. Downloads start only after confirmation.</p></div>
      <span className="study-spacer" />
      <span className="study-save-state" role="status">{saving ? "Saving…" : error ? "Unsaved" : "Autosave on"}</span>
      <SavedSelections saved={saved} selection={selection} update={entries => persist(selection, entries)} load={load} />
      <button className="study-primary study-done" disabled={saving}
        onClick={() => close(Boolean(error) || selection.join() !== (initial.selection ?? data.proposal).join())}>{error ? "Close without saving" : "Done"}</button>
    </div>
    {error && <div role="alert" className="study-error">{error}
      <button onClick={() => persist(selection)}>Retry save</button></div>}
    <div className="study-body">
      <aside className="study-list">
        <h3>Municipalities <span>{shown.length}</span></h3>
        <input type="search" aria-label="Find a municipality" placeholder="Find a municipality" value={query}
          onChange={event => setQuery(event.target.value)} />
        <div className="study-inline">
          <button onClick={() => load(data.items.map(item => item.id))}>Select all</button>
          <button onClick={() => load([])}>Clear</button>
          <button onClick={() => load(data.proposal)} title="Restore the original proposed municipalities">Proposal ({data.proposal.length})</button>
        </div>
        <div className="study-list-head">
          <label><input type="checkbox" checked={onlySelected}
            onChange={event => setOnlySelected(event.target.checked)} /> Selected only</label>
          <span title="Area inside the existing monthly NDVI archive boundary">NDVI overlap</span>
        </div>
        <div className="study-rows" onPointerLeave={() => setActive(null)}>
          {shown.map(item => <div className={"study-row" + (item.id === activeId ? " is-active" : "")} key={item.id}
            onPointerEnter={() => setActive(item.id)} onFocus={() => setActive(item.id)} onBlur={() => setActive(null)}>
            <label>
              <input type="checkbox" aria-label={item.name} checked={ids.has(item.id)} onChange={() => toggle(item.id)} />
              <span>{item.name}<small>{item.province} · {areaText(item.area)}{!item.proposed && " · Preview only"}</small></span>
            </label>
            <span className="study-percent" data-covered={item.coverage > 0}>{footprintText(item.coverage)}</span>
            <button title={"Zoom to " + item.name} aria-label={"Zoom to " + item.name} onClick={() => map.current.fit([item])}>
              <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
                <circle cx="8" cy="8" r="5.6" /><path d="M12 12l5 5M5 8h6M8 5v6" />
              </svg>
            </button>
          </div>)}
          {!shown.length && <p>{onlySelected && !selection.length ? "No municipalities selected." : "No matching municipalities."}</p>}
        </div>
      </aside>
      <div className="study-right">
        <StudyMap ref={map} data={data} selected={selected} ids={ids} toggle={toggle} active={active} focus={setActive} />
        <Summary data={data} selected={selected} />
      </div>
    </div>
  </>;
}

export function StudyPreview({ close }) {
  const dialog = useRef(null);
  const [loaded, setLoaded] = useState(null);
  const [failure, setFailure] = useState("");
  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    const controller = new AbortController();
    const options = { signal: controller.signal };
    Promise.all([readJson(boundariesUrl, options), readJson(endpoint, options)])
      .then(([source, settings]) => setLoaded({ data: previewData(source, settings), initial: settings }))
      .catch(reason => { if (!controller.signal.aborted) setFailure(reason.message); });
    return () => { controller.abort(); node.close(); };
  }, []);
  return <dialog className="study-preview" ref={dialog} aria-label="Study area preview"
    onKeyDown={event => event.stopPropagation()}
    onCancel={event => {
      event.preventDefault();
      const done = dialog.current.querySelector(".study-done");
      if (done) done.click();
      else close();
    }}>
    {loaded ? <Picker {...loaded} close={close} /> : <div className="study-loading">
      <p role={failure ? "alert" : "status"}>{failure || "Opening municipality boundaries…"}</p>
      <button onClick={close}>Close</button>
    </div>}
  </dialog>;
}
