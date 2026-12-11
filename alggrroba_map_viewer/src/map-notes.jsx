import React, { useEffect, useMemo, useRef, useState } from "react";

const endpoint = "/api/map-notes";
const emptyFeatures = [];

async function requestNotes(options) {
  const response = await fetch(endpoint, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Cannot open the saved map notes.");
  return data;
}

export function useMapNotes() {
  const [record, setRecord] = useState(null);
  const [retry, setRetry] = useState(0);
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    requestNotes({ signal: controller.signal }).then(setRecord).catch((reason) => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, [retry]);

  useEffect(() => {
    if (!draft || saving) return;
    function cancelOnEscape(event) {
      if (event.key === "Escape") {
        setDraft(null);
        setError("");
      }
    }
    window.addEventListener("keydown", cancelOnEscape);
    return () => window.removeEventListener("keydown", cancelOnEscape);
  }, [Boolean(draft), saving]);

  const saved = record?.notes.features ?? emptyFeatures;
  const overlay = useMemo(() => {
    const features = [...saved];
    if (draft) {
      for (const point of draft.points) {
        features.push({ type: "Feature", properties: { draft: true, marker: draft.kind === "marker" },
          geometry: { type: "Point", coordinates: point } });
      }
      if (draft.points.length > 1) {
        const coordinates = draft.points.length > 2 ? [...draft.points, draft.points[0]] : draft.points;
        features.push({ type: "Feature", properties: { draft: true }, geometry: { type: "LineString", coordinates } });
      }
    }
    return { type: "FeatureCollection", features };
  }, [saved, draft]);

  async function save(kind, geometry) {
    setSaving(true);
    setError("");
    try {
      const updated = await requestNotes({
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Map-Import-Token": record.token },
        body: JSON.stringify({ [kind]: geometry }),
      });
      setRecord(updated);
      setDraft(null);
    } catch (reason) {
      setError(reason.message);
    } finally {
      setSaving(false);
    }
  }

  return {
    ready: Boolean(record), draft, saving, error, saved, overlay, save,
    reload() { setError(""); setRetry(retry + 1); },
    begin(kind) { setError(""); setDraft({ kind, points: [] }); },
    cancel() { setError(""); setDraft(null); },
    undo() { setError(""); setDraft({ ...draft, points: draft.points.slice(0, -1) }); },
    click(lngLat) {
      if (!draft) return false;
      if (saving) return true;
      const point = lngLat.wrap().toArray().map((value) => Number(value.toFixed(7)));
      if (draft.kind === "roi" && draft.points.some(([lng, lat]) => lng === point[0] && lat === point[1])) {
        setError("Choose a different corner. The region closes when you save it.");
        return true;
      }
      setError("");
      setDraft({ ...draft, points: draft.kind === "marker" ? [point] : [...draft.points, point] });
      return true;
    },
  };
}

export function MapNotesMenu({ notes, begin, locate }) {
  const [open, setOpen] = useState(false);
  const container = useRef(null);
  const trigger = useRef(null);
  const visible = open && !notes.draft;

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

  const marker = notes.saved.find((note) => note.id === "marker");
  const region = notes.saved.find((note) => note.id === "roi");
  const point = marker?.geometry.coordinates;
  const corners = region && region.geometry.coordinates[0].length - 1;
  function show(note) {
    setOpen(false);
    locate(note);
  }

  return <div className="map-notes-control" ref={container}>
    <button ref={trigger} aria-expanded={visible} aria-controls={visible ? "map-notes-menu" : undefined}
      disabled={Boolean(notes.draft)} onClick={() => setOpen(!open)}>Map notes</button>
    {visible && <section id="map-notes-menu" className="map-notes-menu" aria-label="Map notes">
      {notes.ready ? <>
        <div className="map-note-entry">
          <strong>Point of interest</strong>
          {point && <span>{point[1].toFixed(5)}°, {point[0].toFixed(5)}°</span>}
          <div className="map-note-actions">
            <button disabled={notes.saving} onClick={() => begin("marker")}>{marker ? "Move marker" : "Add marker"}</button>
            {marker && <>
              <button aria-label="Show marker on map" onClick={() => show(marker)}>Show</button>
              <button aria-label="Remove marker" disabled={notes.saving} onClick={() => notes.save("marker", null)}>Remove</button>
            </>}
          </div>
        </div>
        <div className="map-note-entry">
          <strong>Region of interest</strong>
          {region && <span>{corners} corners</span>}
          <div className="map-note-actions">
            <button disabled={notes.saving} onClick={() => begin("roi")}>{region ? "Redraw ROI" : "Draw ROI"}</button>
            {region && <>
              <button aria-label="Show ROI on map" onClick={() => show(region)}>Show</button>
              <button aria-label="Remove ROI" disabled={notes.saving} onClick={() => notes.save("roi", null)}>Remove</button>
            </>}
          </div>
        </div>
      </> : notes.error ? <button onClick={notes.reload}>Retry loading notes</button> : <p role="status">Opening saved map notes…</p>}
      {notes.error && <p className="map-note-error" role="alert">{notes.error}</p>}
    </section>}
  </div>;
}

export function MapNoteEditor({ notes }) {
  if (!notes.draft) return null;
  const { kind, points } = notes.draft;
  const marker = kind === "marker";
  const enough = points.length >= (marker ? 1 : 3);
  return <section className="map-note-editor" aria-label={marker ? "Place marker" : "Draw region of interest"}>
    <div className="map-note-instruction" aria-live="polite">
      {marker ? (enough ? "Save this point or click again to move it." : "Click the map to place the marker.")
        : points.length === 0 ? "Click the map to add at least three corners."
        : points.length + (points.length === 1 ? " corner" : " corners")}
    </div>
    <div className="map-note-actions">
      {!marker && <button disabled={!points.length || notes.saving} onClick={notes.undo}>Undo corner</button>}
      <button className="map-note-save" disabled={!enough || notes.saving}
        onClick={() => notes.save(kind, marker ? points[0] : points)}>
        {notes.saving ? "Saving…" : marker ? "Save marker" : "Save ROI"}
      </button>
      <button disabled={notes.saving} onClick={notes.cancel}>Cancel</button>
    </div>
    {notes.error && <p className="map-note-error" role="alert">{notes.error}</p>}
  </section>;
}
