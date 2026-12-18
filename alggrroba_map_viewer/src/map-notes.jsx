import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import "./probe-notes.css";
import { NoteSymbol } from "./note-symbol.jsx";
import { noteLocation } from "./location-labels.js";
import { notePoint } from "./region-size.js";
import { RegionSize } from "./region-size.jsx";
import { useRegionCorners } from "./region-corners.js";
import { readPreferences, storePreferences } from "./eco.js";
import { PhotoControls, SiteAerial } from "./site-aerial.jsx";

const endpoint = "/api/map-notes";
const visibilityKey = "algarroba.notes.visibility.v1";
const selectionKey = "algarroba.notes.selection.v1";
const emptyFeatures = [];
const maxNameLength = 120;
const noteSections = [
  { kind: "marker", type: "Point", title: "Probes", add: "Add probe" },
  { kind: "roi", type: "Polygon", title: "Regions of interest", add: "Draw ROI" },
];

async function requestNotes(options) {
  const response = await fetch(endpoint, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Cannot open saved probes and regions.");
  return data;
}

function suggestedName(kind, saved) {
  const prefix = kind === "marker" ? "Probe " : "ROI ";
  const names = new Set(saved.map((note) => note.properties.name));
  let number = 1;
  while (names.has(prefix + number)) number += 1;
  return prefix + number;
}

export function useMapNotes(previousSelection) {
  const [record, setRecord] = useState(null);
  const [selectedId, setSelectedId] = useState(() => readPreferences(selectionKey).id ??
    (previousSelection?.startsWith("note:") ? previousSelection.slice(5) : ""));
  const select = useCallback(id => {
    setSelectedId(id);
    storePreferences({id}, selectionKey);
  }, []);
  // A viewer started before region settings were supported rejects these edits.
  // Let it hide regions in this tab without sending an incompatible request.
  const [temporaryRegions, setTemporaryRegions] = useState({});
  const [hidden, setHidden] = useState(() => readPreferences(visibilityKey).hidden === true);
  const [retry, setRetry] = useState(0);
  const [draft, setDraft] = useState(null);
  const [pending, setPending] = useState(null);
  const saving = !!pending;
  const [error, setError] = useState("");
  const editing = Boolean(draft);

  useEffect(() => {
    const controller = new AbortController();
    requestNotes({ signal: controller.signal }).then(setRecord).catch((reason) => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, [retry]);

  useEffect(() => {
    if (!editing || saving) return;
    function cancelOnEscape(event) {
      if (event.key === "Escape") {
        setDraft(null);
        setError("");
      }
    }
    window.addEventListener("keydown", cancelOnEscape);
    return () => window.removeEventListener("keydown", cancelOnEscape);
  }, [editing, saving]);

  const saved = useMemo(() => {
    const features = record?.notes.features ?? emptyFeatures;
    if (record?.regionVisibility || !Object.keys(temporaryRegions).length) return features;
    return features.map(note => temporaryRegions[note.id]
      ? { ...note, properties: { ...note.properties, ...temporaryRegions[note.id] } } : note);
  }, [record, temporaryRegions]);
  // Persist the stable ID only. Edits to names and geometry stay in the notes archive.
  const active = saved.find(note => note.id === selectedId);
  useEffect(() => {
    if (record && selectedId && !active) select("");
  }, [record, selectedId, active, select]);
  // Only remove saved geometry from the map. Analysis keeps the full list and
  // an in-progress drawing stays visible even when the overlay is hidden.
  const displayed = hidden ? emptyFeatures : saved;
  const points = draft?.points ?? null;
  const marker = draft?.kind === "marker";
  const adjusting = !!draft?.moves;
  const replacingId = points && !marker ? draft.id : null;
  const overlay = useMemo(() => {
    const features = displayed.filter(note => note.id !== replacingId &&
      (note.geometry.type === "Point" || note.properties.showSymbol !== false))
      .map(note => note === active ? {...note, properties:{...note.properties, selected:true}} : note);
    if (points && !adjusting) {
      for (const point of points) {
        features.push({ type: "Feature", properties: { draft: true, marker },
          geometry: { type: "Point", coordinates: point } });
      }
      if (points.length > 1) {
        const coordinates = points.length > 2 ? [...points, points[0]] : points;
        features.push({ type: "Feature", properties: { draft: true }, geometry: { type: "LineString", coordinates } });
      }
    }
    return { type: "FeatureCollection", features };
  }, [displayed, points, marker, active, replacingId, adjusting]);

  // A drag is one undo step. The saved ring stays untouched until Save ROI.
  const moveCorner = useCallback((index, point) => {
    setError("");
    setDraft(current => {
      if (!current?.moves) return current;
      const before = current.points[index];
      if (before[0] === point[0] && before[1] === point[1]) return current;
      const updated = current.points.slice();
      updated[index] = point;
      return {...current, points:updated, moves:[...current.moves, {index,before}]};
    });
  }, []);

  async function save(change) {
    setPending(change);
    setError("");
    try {
      const updated = await requestNotes({
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Map-Import-Token": record.token },
        body: JSON.stringify(change),
      });
      setRecord(previous => ({ ...previous, ...updated }));
      setDraft(null);
    } catch (reason) {
      setError(reason.message);
    } finally {
      setPending(null);
    }
  }

  return {
    ready: Boolean(record), probeBatch: !!record?.probeBatch, draft, drawing: points !== null, saving, error, saved, overlay,
    hidden, active, select, adjusting, moveCorner, regionVisibility: !!record?.regionVisibility,
    hideAll(value) {
      setHidden(value);
      storePreferences({ hidden: value }, visibilityKey);
    },
    reload() { setError(""); setRetry(retry + 1); },
    begin(kind, note, location) {
      const originalName = note?.properties.name ?? null;
      // Edit the full saved polygon, never the portion clipped to active municipalities.
      // The repeated closing coordinate is restored at save time.
      const corners = note && kind === "roi" ? note.geometry.coordinates[0].slice(0,-1) : null;
      setError("");
      setDraft({
        id: note?.id ?? crypto.randomUUID(), kind, originalName,
        name: originalName ?? suggestedName(kind, saved),
        moves: corners ? [] : null,
        points: note ? corners : location ? [[location.lng, location.lat].map(v => Number(v.toFixed(7)))] : [],
      });
    },
    name(value) { setError(""); setDraft({ ...draft, name: value }); },
    redraw() { setError(""); setDraft({ ...draft, points: [], moves:null }); },
    cancel() { setError(""); setDraft(null); },
    undo() {
      setError("");
      if (!adjusting) return setDraft({ ...draft, points: points.slice(0, -1) });
      const move = draft.moves.at(-1);
      if (!move) return;
      const updated = points.slice();
      updated[move.index] = move.before;
      setDraft({...draft, points:updated, moves:draft.moves.slice(0,-1)});
    },
    remove(id) { return save({ action: "remove", id }); },
    visible(note, key) {
      // Notes saved before visibility options were added start visible.
      const requested = pending?.id === note.id ? pending[key] : undefined;
      return requested ?? note.properties[key] ?? true;
    },
    setVisibility(note, key, enabled) {
      const { id } = note;
      if (note.geometry.type === "Polygon" && !record.regionVisibility) {
        setTemporaryRegions(previous => ({ ...previous, [id]: { ...previous[id], [key]: enabled } }));
        return;
      }
      return save({ action: "edit", id, [key]: enabled });
    },
    saveDraft() {
      const name = draft.name.trim();
      const change = { action: draft.originalName === null ? "add" : "edit", id: draft.id };
      if (name !== draft.originalName) change.name = name;
      if (points && (!adjusting || draft.moves.length)) change.geometry = marker ? { type: "Point", coordinates: points[0] } :
        { type: "Polygon", coordinates: [[...points, points[0]]] };
      return save(change);
    },
    click(lngLat) {
      if (!points) return false;
      if (saving || adjusting) return true;
      const point = notePoint(lngLat);
      if (!marker && points.some(([lng, lat]) => lng === point[0] && lat === point[1])) {
        setError("Choose a different corner. The region closes when you save it.");
        return true;
      }
      setError("");
      setDraft({ ...draft, points: marker ? [point] : [...points, point] });
      return true;
    },
  };
}

export function MapNotesMenu({ notes, begin, locate, analyze, photo, changePhoto, locatePhoto }) {
  const [open, setOpen] = useState(false);
  const [site, setSite] = useState(null);
  const menu = useRef(null);
  const container = useRef(null);
  const trigger = useRef(null);
  const editing = Boolean(notes.draft);
  const editorWasOpen = useRef(false);
  const visible = open && !editing;
  const active = notes.active;
  const activeTitle = active && (active.geometry.type === "Polygon" ? "Region" : "Probe") + " · " + active.properties.name;

  function choose(note) {
    notes.select(note?.id ?? "");
    setOpen(false);
    trigger.current?.focus({preventScroll:true});
  }

  useEffect(() => {
    if (visible && editorWasOpen.current) trigger.current?.focus({ preventScroll: true });
    editorWasOpen.current = editing;
  }, [visible, editing]);

  useEffect(() => {
    if (!visible) return;
    function closeOutside(event) {
      if (!container.current?.contains(event.target)) setOpen(false);
    }
    function closeOnEscape(event) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    }
    document.addEventListener("pointerdown", closeOutside);
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      window.removeEventListener("keydown", closeOnEscape);
    };
  }, [visible]);

  function show(note) {
    setOpen(false);
    if (notes.hidden) notes.hideAll(false);
    if (note.geometry.type === "Polygon" && !notes.visible(note, "showSymbol"))
      notes.setVisibility(note, "showSymbol", true);
    locate(note);
  }

  function showPhoto(frame) {
    changePhoto({ frame, opacity: photo?.opacity || 100 });
    locatePhoto(frame.bounds);
    setOpen(false);
    setSite(null);
  }

  return <div className="map-notes-control" ref={container}>
    <button ref={trigger} aria-expanded={visible} aria-controls={visible ? "map-notes-menu" : undefined}
      aria-label="Probes & Regions" title="Probes & Regions"
      disabled={editing} onClick={() => setOpen(!open)}><span>Probes &amp; Regions</span></button>
    {active && <div className="map-note-current" aria-live="polite">
      <button type="button" disabled={editing} title={activeTitle + " · Change selection"}
        aria-label={"Change selection, " + activeTitle} onClick={() => setOpen(!open)}>
        <NoteSymbol region={active.geometry.type==="Polygon"}/><span>{active.properties.name}</span>
      </button>
      <button type="button" disabled={editing} aria-label="Clear selected location" title="Clear selection" onClick={()=>choose(null)}>×</button>
    </div>}
    <button type="button" className="map-notes-visibility" data-hidden={notes.hidden}
      title={notes.hidden ? "Show all saved probes and regions with their individual settings"
        : "Hide all saved probes and regions and pause probe readings"}
      onClick={() => notes.hideAll(!notes.hidden)}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M2 12Q6 5 12 5T22 12Q18 19 12 19T2 12Z" />
        <circle cx="12" cy="12" r="3" />
        {notes.hidden && <path d="M3 3L21 21" />}
      </svg>
      {notes.hidden ? "Show all" : "Hide all"}
    </button>
    {visible && <section id="map-notes-menu" ref={menu} className="map-notes-menu" aria-label="Probes & Regions">
      {notes.ready && notes.saved.length > 0 && <p className="probe-note-guide selection-guide">
        Select a name to use it in linked tools. Show moves the map. {analyze && "Analyze opens Browse by field."}
      </p>}
      {changePhoto && notes.ready && <section className="map-note-section" aria-label="Site photography">
        <div className="map-note-section-heading">
          <h3>Aerial photos</h3>
          <button type="button" aria-expanded={site !== null}
            onClick={() => setSite(site === null ? {
              id: photo?.frame.id, period: photo?.frame.period, radius: photo?.frame.radius || 500,
            } : null)}>
            {site === null ? "View or download" : "Collapse"}
          </button>
        </div>
        {photo && <PhotoControls photo={photo} change={changePhoto} />}
        {site !== null && <SiteAerial notes={notes.saved} site={site} setSite={setSite} show={showPhoto} />}
      </section>}
      {notes.hidden && <p className="probe-note-guide" role="status">Saved probes and regions are hidden. Readings are paused.
        Choose Show all to restore your visibility settings.</p>}
      {notes.error && <p className="map-note-error" role="alert">{notes.error}</p>}
      {notes.ready ? noteSections.map(({ kind, type, title, add }) => {
        const items = notes.saved.filter((note) => note.geometry.type === type);
        const region = type === "Polygon";
        const options = region ? [["showSymbol", "Symbol & polygon"], ["showLabel", "Label"]]
          : [["showSymbol", "Symbol"], ["showValue", "Measurement"]];
        return <section className="map-note-section" key={kind} aria-label={title}>
          <div className="map-note-section-heading">
            <h3>{title}</h3>
            <button disabled={notes.saving} onClick={() => begin(kind)}>{add}</button>
          </div>
          {type === "Point" && <p className="probe-note-guide">
            {analyze ? "In Navigate, click a pin or name to choose an analysis in Browse by field. " : "Click a pin or name to inspect its location. "}
            Measurements pause above 4 fps and return when you pause or slow down.
            {!notes.probeBatch && " Open a new viewer window with the launcher for visibility controls. Leave any active download window open."}
          </p>}
          {region && items.length > 0 && !notes.regionVisibility && <p className="probe-note-guide" role="status">
            Region switches work until you refresh. Reopen the viewer with the launcher to save these settings.
          </p>}
          {items.length > 0 && <ul className="map-note-list">
            {items.map((note) => {
              const { geometry: { coordinates }, properties: { name } } = note;
              const detail = type === "Point" ?
                coordinates[1].toFixed(5) + "°, " + coordinates[0].toFixed(5) + "°" : (coordinates[0].length - 1) + " corners";
              const selected = note === active;
              return <li className="map-note-entry" key={note.id} data-selected={selected}>
                <button className="map-note-pick" type="button" aria-pressed={selected}
                  aria-label={"Select " + (region ? "region " : "probe ") + name}
                  title={selected ? "Clear selection" : "Use for linked analysis without moving the map"}
                  onClick={()=>choose(selected ? null : note)}>
                  <NoteSymbol region={region}/><b>{name}</b><small>{selected ? "✓ Selected" : "Select"}</small>
                </button>
                <span><span>{detail}</span>{type === "Polygon" && " · " + noteLocation(note).size}</span>
                {(region || notes.probeBatch) && <div className="probe-note-options">
                  {options.map(([key, label]) =>
                    <label key={key}>
                      <input type="checkbox" checked={notes.visible(note, key)}
                        disabled={notes.saving || (key === "showLabel" && !notes.visible(note, "showSymbol"))}
                        aria-label={"Show " + label.toLowerCase().replace("&", "and") + " for " + name}
                        onChange={event => notes.setVisibility(note, key, event.target.checked)} />
                      {label}
                    </label>)}
                </div>}
                <div className="map-note-actions">
                  <button disabled={notes.saving} aria-label={"Show " + name + " on map"} onClick={() => show(note)}>Show</button>
                  {analyze && <button aria-label={"Analyze " + name} onClick={() => {setOpen(false); analyze(note);}}>Analyze</button>}
                  {changePhoto && <button type="button" aria-label={"Aerial photos for " + name}
                    onClick={() => { setSite({ ...site, id: note.id }); menu.current.scrollTop = 0; }}>Photos</button>}
                  <button aria-label={"Edit " + name} disabled={notes.saving} onClick={() => begin(kind, note)}>Edit</button>
                  <button aria-label={"Remove " + name} disabled={notes.saving} onClick={() => notes.remove(note.id)}>Remove</button>
                </div>
              </li>;
            })}
          </ul>}
        </section>;
      }) : notes.error ? <button onClick={notes.reload}>Retry loading</button> : <p role="status">Opening saved probes and regions…</p>}
    </section>}
  </div>;
}

export function MapNoteEditor({ notes, mainMap, leftMap }) {
  const input = useRef(null);
  const id = notes.draft?.id;
  const {adjusting} = notes;
  const edit = useRegionCorners(adjusting ? notes.draft.points : null, mainMap, leftMap, notes.moveCorner, notes.saving);
  useEffect(() => {
    if (id && !adjusting) {
      input.current?.focus({ preventScroll: true });
      input.current?.select();
    }
  }, [id,adjusting]);

  if (!notes.draft) return null;
  const { kind, points, name, originalName, moves } = notes.draft;
  const marker = kind === "marker";
  const enough = points !== null && points.length >= (marker ? 1 : 3);
  const busy = notes.saving || edit.moving != null;
  const canSave = Boolean(name.trim()) && (adjusting
    ? (moves.length > 0 || name.trim() !== originalName) && !edit.size.invalid && !!edit.size.squareMetres
    : points === null ? name.trim() !== originalName : enough);
  const measuring = !marker && points !== null;
  const nameLabel = marker ? "Probe name" : "ROI name";
  return <form className={"map-note-editor" + (measuring ? " region-drawing" : "") + (adjusting ? " region-edit" : "")} aria-label={marker ? "Edit probe" : "Edit region of interest"} onSubmit={(event) => {
    event.preventDefault();
    if (canSave && !busy) notes.saveDraft();
  }}>
    <label className="map-note-name">
      <span>{nameLabel}</span>
      <input ref={input} type="text" aria-label={nameLabel} value={name} maxLength={maxNameLength} autoComplete="off" disabled={notes.saving}
        onChange={(event) => notes.name(event.target.value)} />
    </label>
    {points && <div className="map-note-instruction" aria-live="polite">
      {marker ? (enough ? "Save this probe or click again to move it." : "Click the map to place the probe.")
        : adjusting ? "Drag a corner"
        : points.length === 0 ? "Add 3+ corners"
        : points.length + (points.length === 1 ? " corner" : " corners")}
    </div>}
    <div className="map-note-actions">
      {adjusting && <button type="button" aria-label="Fit ROI" disabled={busy} onClick={() => mainMap?.locateFeature({
        geometry:{type:"Polygon", coordinates:[[...points,points[0]]]},
      })}>Fit<span> ROI</span></button>}
      {(points === null || adjusting) && <button type="button" aria-label={marker ? "Move probe" : "Redraw ROI"}
        disabled={busy} onClick={notes.redraw}>{marker ? "Move probe" : <>Redraw<span> ROI</span></>}</button>}
      {adjusting && <button type="button" aria-label="Undo move" disabled={!moves.length || busy} onClick={notes.undo}>Undo<span> move</span></button>}
      {points && !marker && !adjusting && <button type="button" aria-label="Undo corner" disabled={!points.length || notes.saving}
        onClick={notes.undo}>Undo<span> corner</span></button>}
      <button type="submit" className="map-note-save" disabled={!canSave || busy}>
        {notes.saving ? "Saving…" : marker ? "Save probe" : "Save ROI"}
      </button>
      <button type="button" disabled={notes.saving} onClick={notes.cancel}>Cancel</button>
    </div>
    {measuring && <RegionSize points={points} mainMap={mainMap} leftMap={leftMap} saving={notes.saving} edit={adjusting ? edit : null}/>}
    {notes.error && <p className="map-note-error" role="alert">{notes.error}</p>}
  </form>;
}
