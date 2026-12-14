import React, { useEffect, useId, useRef, useState } from "react";
import "./camera-positions.css";
import { ORIGINAL_FOCAL_LENGTH } from "./camera-lens.js";

const endpoint = "/api/terrain/andarax/cameras";

async function requestPositions(options) {
  const response = await fetch(endpoint, options);
  if (response.status === 404) throw new Error("Reopen the viewer from its launcher to save camera positions.");
  const data = await response.json();
  if (response.status === 400 && data.error === "Provide the complete camera position.") {
    throw new Error("Restart the viewer from its launcher to save the lens with your camera position.");
  }
  if (!response.ok) throw new Error(data.error || "Cannot access saved camera positions.");
  return data;
}

export function CameraPositions({ player, focalLength, onLensChange }) {
  const [record, setRecord] = useState(null);
  const [selected, setSelected] = useState(null);
  const [draft, setDraft] = useState("");
  const [active, setActive] = useState(-1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [notice, setNotice] = useState("");
  const input = useRef(null);
  const list = useRef(null);
  const id = useId();
  const positions = record?.positions ?? [];
  const open = active >= 0;
  const name = selected?.name ?? draft.trim();

  useEffect(() => {
    const controller = new AbortController();
    requestPositions({ signal: controller.signal }).then(data => {
      setRecord(data);
      // Showing the first choice on entry must not move the user's map.
      setSelected(data.positions[0] ?? null);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, [retry]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 2000);
    return () => clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    list.current?.children[active]?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function recall(position) {
    const mm = position.focalLength ?? ORIGINAL_FOCAL_LENGTH;
    onLensChange(mm);
    player.restoreCamera({ ...position, focalLength: mm });
  }

  function choose(index) {
    const position = positions[index] ?? null;
    setActive(-1);
    setError("");
    setNotice("");
    setSelected(position);
    setDraft("");
    if (position) recall(position);
    input.current.focus({ preventScroll: true });
  }

  async function change(action) {
    if (!record || busy || !name || (action === "delete" && !selected)) return;
    setActive(-1);
    setNotice("");
    setError("");
    const payload = { action, previous: selected };
    if (action === "save") {
      const { center, zoom, pitch, bearing } = player.camera();
      payload.position = { name, center: center.toArray(), zoom, pitch, bearing, focalLength };
    }
    setBusy(true);
    try {
      const data = await requestPositions({
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Map-Import-Token": record.token },
        body: JSON.stringify(payload),
      });
      setRecord(data);
      setSelected(action === "save" ? data.positions.find(item => item.name === name) : data.positions[0] ?? null);
      setDraft("");
      setNotice(action === "save" ? `Position saved · ${payload.position.focalLength} mm` : "Position deleted");
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy(false);
    }
  }

  function expand() {
    input.current.focus({ preventScroll: true });
    setNotice("");
    setError("");
    setActive(selected ? positions.indexOf(selected) : positions.length);
  }

  function keyDown(event) {
    if (event.nativeEvent.isComposing) return;
    const { key } = event;
    if (key === "ArrowDown" || key === "ArrowUp") {
      if (!open) expand();
      else setActive((active + (key === "ArrowDown" ? 1 : -1) + positions.length + 1) % (positions.length + 1));
    } else if (key === "Enter") {
      if (open) choose(active);
      else if (selected) recall(selected);
      else if (name) change("save");
    } else if (key === "Escape" && open) setActive(-1);
    else if (key === "Home" && open) setActive(0);
    else if (key === "End" && open) setActive(positions.length);
    else return;
    event.preventDefault();
    event.stopPropagation();
  }

  return <div className="camera-positions" role="group" aria-label="3D camera positions">
    <label htmlFor={id} title="Save and recall the current center, zoom, direction, tilt and lens">
      <svg viewBox="0 0 20 18" width="17" height="16" stroke="currentColor" fill="none" strokeWidth="1.5" aria-hidden="true">
        <path d="M2 5h3l2-3h6l2 3h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H2a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z" />
        <circle cx="10" cy="10" r="3.3" />
      </svg>
      Camera
    </label>
    <div className="camera-combo">
      <input id={id} ref={input} role="combobox" aria-label="Camera position" aria-autocomplete="none"
        aria-expanded={open} aria-controls={open ? id + "-list" : undefined}
        aria-activedescendant={open ? id + "-" + active : undefined}
        placeholder={record || error ? "New item" : "Loading…"} autoComplete="off" maxLength={80}
        value={selected?.name ?? draft} disabled={!record || busy} readOnly={Boolean(selected)}
        title={selected ? `${selected.name} · ${selected.focalLength ?? ORIGINAL_FOCAL_LENGTH} mm · Select to recall this view`
          : "Enter a name to save this view"}
        onClick={() => { if (selected) open ? setActive(-1) : expand(); }}
        onDoubleClick={event => { if (!selected) event.currentTarget.select(); }}
        onChange={event => { setDraft(event.target.value); setError(""); setActive(-1); setNotice(""); }}
        onBlur={() => setActive(-1)} onKeyDown={keyDown} />
      <button type="button" className="camera-expand" tabIndex={-1} aria-label="Show camera positions"
        aria-expanded={open} disabled={!record || busy} onMouseDown={event => event.preventDefault()}
        onClick={() => open ? setActive(-1) : expand()}>
        <span className="map-toolbar-chevron" aria-hidden="true" />
      </button>
      {open && <ul className="camera-list" id={id + "-list"} role="listbox" aria-label="Camera positions"
        ref={list} onMouseDown={event => event.preventDefault()}>
        {[...positions, null].map((position, index) => <li key={position?.name ?? ""}
          role="option" aria-selected={position === selected} id={id + "-" + index}
          className={index === active ? "active" : ""} onClick={() => choose(index)}>
          <span aria-hidden="true">{position ? (position === selected ? "✓" : "") : "+"}</span>
          {position?.name ?? "New item"}
          {position && <small aria-hidden="true" title={position.focalLength == null ? "Original perspective" : "Saved lens"}>
            {position.focalLength ?? ORIGINAL_FOCAL_LENGTH} mm
          </small>}
        </li>)}
      </ul>}
    </div>
    <button className="camera-save" type="button" disabled={!record || busy || !name}
      title={selected ? `Update “${name}” with the current view and ${focalLength} mm lens`
        : `Save the current view and ${focalLength} mm lens under this name`}
      onClick={() => change("save")}>Save</button>
    <button className="camera-delete" type="button" disabled={!selected || busy}
      title={selected ? "Delete “" + name + "”" : "Select a saved position to delete it"}
      onClick={() => change("delete")}>Delete</button>
    {notice && <span className="camera-message" role="status">{notice}</span>}
    {error && <div className="camera-message" role="alert">
      {error}
      <button type="button" onClick={() => { setError(""); setRecord(null); setSelected(null); setRetry(retry + 1); }}>Reload</button>
    </div>}
  </div>;
}
