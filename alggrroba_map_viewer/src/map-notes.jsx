import React, { useEffect, useMemo, useRef, useState } from "react";
import "./probe-notes.css";
import { noteLocation } from "./location-labels.js";

const endpoint = "/api/map-notes";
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

export function useMapNotes() {
  const [record, setRecord] = useState(null);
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

  const saved = record?.notes.features ?? emptyFeatures;
  const points = draft?.points ?? null;
  const marker = draft?.kind === "marker";
  const overlay = useMemo(() => {
    const features = [...saved];
    if (points) {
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
  }, [saved, points, marker]);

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
    reload() { setError(""); setRetry(retry + 1); },
    begin(kind, note, location) {
      const originalName = note?.properties.name ?? null;
      setError("");
      setDraft({
        id: note?.id ?? crypto.randomUUID(), kind, originalName,
        name: originalName ?? suggestedName(kind, saved),
        points: note ? null : location ? [[location.lng, location.lat].map(v => Number(v.toFixed(7)))] : [],
      });
    },
    name(value) { setError(""); setDraft({ ...draft, name: value }); },
    redraw() { setError(""); setDraft({ ...draft, points: [] }); },
    cancel() { setError(""); setDraft(null); },
    undo() { setError(""); setDraft({ ...draft, points: points.slice(0, -1) }); },
    remove(id) { return save({ action: "remove", id }); },
    visible(note, key) {
      // Older markers have neither field. Both controls start enabled.
      const requested = pending?.id === note.id ? pending[key] : undefined;
      return requested ?? note.properties[key] ?? true;
    },
    setVisibility(id, key, enabled) { return save({ action: "edit", id, [key]: enabled }); },
    saveDraft() {
      const name = draft.name.trim();
      const change = { action: draft.originalName === null ? "add" : "edit", id: draft.id };
      if (name !== draft.originalName) change.name = name;
      if (points) change.geometry = marker ? { type: "Point", coordinates: points[0] } :
        { type: "Polygon", coordinates: [[...points, points[0]]] };
      return save(change);
    },
    click(lngLat) {
      if (!points) return false;
      if (saving) return true;
      const point = lngLat.wrap().toArray().map((value) => Number(value.toFixed(7)));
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

export function MapNotesMenu({ notes, begin, locate, analyze }) {
  const [open, setOpen] = useState(false);
  const container = useRef(null);
  const trigger = useRef(null);
  const editing = Boolean(notes.draft);
  const editorWasOpen = useRef(false);
  const visible = open && !editing;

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
    locate(note);
  }

  return <div className="map-notes-control" ref={container}>
    <button ref={trigger} aria-expanded={visible} aria-controls={visible ? "map-notes-menu" : undefined}
      disabled={editing} onClick={() => setOpen(!open)}>Probes &amp; Regions</button>
    {visible && <section id="map-notes-menu" className="map-notes-menu" aria-label="Probes & Regions">
      {notes.error && <p className="map-note-error" role="alert">{notes.error}</p>}
      {notes.ready ? noteSections.map(({ kind, type, title, add }) => {
        const items = notes.saved.filter((note) => note.geometry.type === type);
        return <section className="map-note-section" key={kind} aria-label={title}>
          <div className="map-note-section-heading">
            <h3>{title}</h3>
            <button disabled={notes.saving} onClick={() => begin(kind)}>{add}</button>
          </div>
          {type === "Point" && <p className="probe-note-guide">
            {analyze ? "In Navigate, click a pin or name to open its history. " : "Click a pin or name to inspect its location. "}
            Measurements pause above 4 fps and return when you pause or slow down.
            {!notes.probeBatch && " Open a new viewer window with the launcher for visibility controls. Leave any active download window open."}
          </p>}
          {items.length > 0 && <ul className="map-note-list">
            {items.map((note) => {
              const { geometry: { coordinates }, properties: { name } } = note;
              const detail = type === "Point" ?
                coordinates[1].toFixed(5) + "°, " + coordinates[0].toFixed(5) + "°" : (coordinates[0].length - 1) + " corners";
              return <li className="map-note-entry" key={note.id}>
                <strong>{name}</strong>
                <span><span>{detail}</span>{type === "Polygon" && " · " + noteLocation(note).size}</span>
                {type === "Point" && notes.probeBatch && <div className="probe-note-options">
                  {[["showSymbol", "Symbol"], ["showValue", "Measurement"]].map(([key, label]) =>
                    <label key={key}>
                      <input type="checkbox" checked={notes.visible(note, key)} disabled={notes.saving}
                        aria-label={"Show " + label.toLowerCase() + " for " + name}
                        onChange={event => notes.setVisibility(note.id, key, event.target.checked)} />
                      {label}
                    </label>)}
                </div>}
                <div className="map-note-actions">
                  <button aria-label={"Show " + name + " on map"} onClick={() => show(note)}>Show</button>
                  {analyze && <button aria-label={"Analyze " + name} onClick={() => {setOpen(false); analyze(note);}}>Analyze</button>}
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

export function MapNoteEditor({ notes }) {
  const input = useRef(null);
  const id = notes.draft?.id;
  useEffect(() => {
    if (id) {
      input.current?.focus({ preventScroll: true });
      input.current?.select();
    }
  }, [id]);

  if (!notes.draft) return null;
  const { kind, points, name, originalName } = notes.draft;
  const marker = kind === "marker";
  const enough = points !== null && points.length >= (marker ? 1 : 3);
  const canSave = Boolean(name.trim()) && (points === null ? name.trim() !== originalName : enough);
  return <form className="map-note-editor" aria-label={marker ? "Edit probe" : "Edit region of interest"} onSubmit={(event) => {
    event.preventDefault();
    if (canSave && !notes.saving) notes.saveDraft();
  }}>
    <label className="map-note-name">
      {marker ? "Probe name" : "ROI name"}
      <input ref={input} type="text" value={name} maxLength={maxNameLength} autoComplete="off" disabled={notes.saving}
        onChange={(event) => notes.name(event.target.value)} />
    </label>
    {points && <div className="map-note-instruction" aria-live="polite">
      {marker ? (enough ? "Save this probe or click again to move it." : "Click the map to place the probe.")
        : points.length === 0 ? "Click the map to add at least three corners."
        : points.length + (points.length === 1 ? " corner" : " corners")}
    </div>}
    <div className="map-note-actions">
      {points === null && <button type="button" disabled={notes.saving} onClick={notes.redraw}>{marker ? "Move probe" : "Redraw ROI"}</button>}
      {points && !marker && <button type="button" disabled={!points.length || notes.saving} onClick={notes.undo}>Undo corner</button>}
      <button type="submit" className="map-note-save" disabled={!canSave || notes.saving}>
        {notes.saving ? "Saving…" : marker ? "Save probe" : "Save ROI"}
      </button>
      <button type="button" disabled={notes.saving} onClick={notes.cancel}>Cancel</button>
    </div>
    {notes.error && <p className="map-note-error" role="alert">{notes.error}</p>}
  </form>;
}
