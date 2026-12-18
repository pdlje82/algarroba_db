import React, { useEffect, useId, useRef, useState } from "react";
import "./terrain-controls.css";
import { terms } from "./terms.jsx";
import { DEFAULT_FOCAL_LENGTH, MIN_FOCAL_LENGTH, MAX_FOCAL_LENGTH } from "./camera-lens.js";

const defaults2D = { shading2D: true, intensity2D: 0.35 };
const defaults3D = {
  ground: "enhanced",
  focalLength: DEFAULT_FOCAL_LENGTH, exaggeration: 1, shading: false, intensity: 0.35, quality: "smooth",
};
export const TERRAIN_DEFAULTS = { enabled: false, ...defaults2D, ...defaults3D };

function MapStatus({ map, running, children }) {
  const date = map?.preparedAt && new Date(map.preparedAt).toLocaleDateString("en-GB", { dateStyle: "medium" });
  return <div className="terrain-row">
    <span>{terms(children)}</span>
    <span className={map ? "terrain-ready" : ""} title={date ? `Prepared on this computer on ${date}` : undefined}>
      {map ? "Ready" : running ? "Preparing…" : "Not prepared"}
    </span>
  </div>;
}

function TerrainPreparation({ status, action, busy, error, prepareRegional }) {
  const running = status?.state === "running" || status?.state === "pausing";
  const paused = status?.state === "paused";
  const failed = status?.state === "failed";
  const complete = status?.dem && status.osm?.studyOverlay;
  const command = running ? "pause" : paused || failed ? "resume" : complete ? "refresh-osm" : "start";
  const labels = {
    pause: status?.state === "pausing" ? "Pausing…" : "Pause preparation",
    resume: paused ? "Resume preparation" : "Retry preparation",
    "refresh-osm": "Refresh OpenStreetMap",
    start: status?.dem ? "Prepare OpenStreetMap" : "Prepare 3D terrain",
  };
  return <section className="terrain-offline" aria-label="Offline terrain">
    <strong>Offline maps</strong>
    <MapStatus map={status?.dem} running={running}>IGN MDT05 · 5 m terrain</MapStatus>
    {prepareRegional && status && <p>{status.dem?.regional
      ? "Terrain and 30 m slope filters cover all approved municipalities."
      : "Prepare regional terrain to extend 3D and slope filters to all approved municipalities."}</p>}
    <MapStatus map={status?.osm?.studyOverlay && status.osm} running={running && status?.dem}>OpenStreetMap · Geofabrik</MapStatus>
    {prepareRegional && status && <p>{status.osm?.municipal
      ? "OpenStreetMap covers all approved municipalities and a 20 km margin."
      : "Prepare regional OpenStreetMap for roads and villages around the selected municipalities."}</p>}
    <p>“Show surrounding map” adds relief, roads, paths and villages outside the selection.
      For details inside the outline, turn on OpenStreetMap under Reference maps.</p>
    {!prepareRegional && !complete && status?.estimatedBytes > 0 && <p>Estimated space needed · {(status.estimatedBytes / 1e9).toFixed(1)} GB</p>}
    {!status && !error && <p role="status">Checking local maps…</p>}
    {(running || paused || failed) && <div className="terrain-progress">
      <div className="terrain-row">
        <strong>{terms(paused ? "Paused" : failed ? "Preparation failed" : status.stage || "Preparing maps…")}</strong>
        {status.total > 0 && <span>{status.done.toLocaleString()} / {status.total.toLocaleString()}</span>}
      </div>
      <progress aria-label={status.stage || "Terrain preparation"} max={status.total || 1}
        value={status.total > 0 ? status.done : undefined} />
      {status.detail && <p>{terms(status.detail)}</p>}
    </div>}
    {(error || status?.error) && <p className="terrain-error" role="alert">{terms(error || status.error)}</p>}
    {status && prepareRegional && !running ? <>
      {!status.dem?.regional && <button type="button" className="terrain-primary" onClick={() => prepareRegional("terrain")}>
        Prepare regional terrain</button>}
      <button type="button" onClick={() => prepareRegional("osm")}>
        {status.osm?.municipal ? "Refresh OpenStreetMap" : "Prepare regional OpenStreetMap"}</button>
    </> : status && <button type="button" className={command === "resume" || command === "start" ? "terrain-primary" : ""}
      disabled={busy || status.state === "pausing"} onClick={() => action(command)}>{labels[command]}</button>}
    {!prepareRegional && status?.dem && !status.dem.regional && !running && <button type="button" disabled={busy} onClick={() => action("repair")}
      title="Rebuild the display tiles from saved IGN elevation blocks">Repair terrain tiles</button>}
  </section>;
}

function TerrainSettings({ settings, change, surveyCount, lidarIssue }) {
  const { enabled, exaggeration, quality } = settings;
  const shadeKey = enabled ? "shading" : "shading2D";
  const intensityKey = enabled ? "intensity" : "intensity2D";
  const shading = settings[shadeKey], intensity = settings[intensityKey];
  return <section className="terrain-settings" aria-label={enabled ? "3D display" : "2D display"}>
    {enabled && <>
      <span>Elevation source</span>
      <div className="terrain-segment" role="group" aria-label="Elevation source">
        <button type="button" aria-pressed={settings.ground === "enhanced"}
          onClick={() => change({ ground: "enhanced" })}>Enhanced · 0.5 m</button>
        <button type="button" aria-pressed={settings.ground === "regional"}
          onClick={() => change({ ground: "regional" })}>Regional · 5 m</button>
      </div>
      {settings.ground === "regional"
        ? <p>Use the regional grid throughout the study area, including places with a local survey.</p>
        : <>{surveyCount
          ? <p>Zoom in for 0.5 m LiDAR ground in {surveyCount} saved {surveyCount === 1 ? "region" : "regions"}.
              The 5 m regional terrain continues outside. Result colours are optional.</p>
          : <p>Using 5 m ground. Run Local terrain for a saved region to add 0.5 m LiDAR detail here.</p>}
          {lidarIssue && <p className="terrain-error" role="alert">{lidarIssue.message}</p>}</>}
      <label>
        <span className="terrain-row">Vertical exaggeration <strong>{exaggeration.toFixed(1)}×</strong></span>
        <input type="range" min="1" max="10" step="0.1" value={exaggeration} aria-label="Vertical exaggeration"
          aria-valuetext={`${exaggeration} times`} onChange={(event) => change({ exaggeration: Number(event.target.value) })} />
      </label>
      <p>1× preserves true proportions. Higher values magnify relief across the view. Measurements stay unchanged.</p>
    </>}
    <label className="terrain-row">Terrain shading
      <input type="checkbox" role="switch" checked={shading} onChange={event => change({ [shadeKey]: event.target.checked })} />
    </label>
    {shading && <label>
      <span className="terrain-row">Shading intensity <strong>{Math.round(intensity * 100)}%</strong></span>
      <input type="range" min="0" max="1" step="0.05" value={intensity} aria-label="Shading intensity"
        aria-valuetext={`${Math.round(intensity * 100)}%`} onChange={event => change({ [intensityKey]: Number(event.target.value) })} />
    </label>}
    <p>Turn shading off to see the original colours. Probe values stay the same.</p>
    {enabled && <>
      <span>3D playback quality</span>
      <div className="terrain-segment" role="group" aria-label="3D playback quality">
        {["smooth", "detail"].map((item) => <button key={item} type="button" aria-pressed={quality === item}
          onClick={() => change({ quality: item })}>{item === "smooth" ? "Smooth playback" : "Maximum detail"}</button>)}
      </div>
      <p>{quality === "smooth" ? "Adjusts detail during playback and restores it on pause." : "Keeps full detail, even if playback slows down."}</p>
    </>}
    <button type="button" className="terrain-reset" onClick={() => change(enabled ? defaults3D : defaults2D)}>
      Reset {enabled ? "3D" : "2D"} terrain settings
    </button>
  </section>;
}

export function TerrainToolbar({ settings, change, status, action, busy, error, prepareRegional, surveyCount, lidarIssue }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const toolbar = useRef(null);
  const trigger = useRef(null);
  const active = status?.state === "running" || status?.state === "pausing";
  const failed = error || status?.state === "failed";
  const priority = active || failed || status?.state === "paused";
  const preparation = <TerrainPreparation status={status} action={action} busy={busy} error={error}
    prepareRegional={prepareRegional && (job => { closeMenu(); prepareRegional(job); })} />;
  useEffect(() => {
    if (!open) return;
    function closeOutside(event) {
      if (!toolbar.current?.contains(event.target)) setOpen(false);
    }
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("focusin", closeOutside);
    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("focusin", closeOutside);
    };
  }, [open]);

  function closeMenu() {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }

  function switchMode(enabled) {
    if (enabled && !status?.dem) {
      setOpen(true);
      trigger.current.focus({ preventScroll: true });
      return;
    }
    setOpen(false);
    change({ enabled });
  }

  return <div ref={toolbar} className="terrain-toolbar" onKeyDown={(event) => {
    if (event.key === "Escape" && open) {
      event.stopPropagation();
      closeMenu();
    }
  }}>
    <div className="terrain-segment" role="group" aria-label="Map view">
      <button type="button" aria-pressed={!settings.enabled} onClick={() => switchMode(false)}>2D</button>
      <button type="button" aria-pressed={settings.enabled} onClick={() => switchMode(true)}
        title={status?.dem ? "View map in 3D" : "Prepare terrain for 3D"}>3D</button>
    </div>
    <button ref={trigger} type="button" className="terrain-trigger" aria-label="Terrain" aria-expanded={open}
      aria-controls={open ? panelId : undefined} onClick={() => setOpen(!open)}>
      <svg viewBox="0 0 22 17" width="19" height="16" stroke="currentColor" fill="none" strokeWidth="1.5"
        strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
        <path d="M1 15 9 2l8 13H1ZM13 8l2.5-3.5L21 15h-4M6.5 6.5l2 1.5 2-1.6" />
      </svg>
      Terrain
      {settings.enabled && <span className="terrain-scale">{settings.exaggeration.toFixed(1)}×</span>}
      {settings.enabled && lidarIssue && <span className="terrain-error" title={lidarIssue.message}>⚠</span>}
      {priority && <i className={failed ? "failed" : active ? "active" : "paused"}
        title={failed ? "Preparation error" : active ? status.stage : "Preparation paused"} />}
      <span className="map-toolbar-chevron" aria-hidden="true" />
    </button>
    {open && <div id={panelId} role="region" aria-label="Terrain settings" className="terrain-panel">
      <div className="terrain-row">
        <strong>{settings.enabled ? "3D" : "2D"} terrain</strong>
        <button type="button" aria-label="Close terrain settings" onClick={closeMenu}>×</button>
      </div>
      {!status?.dem && <p>Prepare the landscape once for 2D shading and 3D views. Your saved imagery stays on this computer.</p>}
      {status?.dem && !settings.enabled && <button className="terrain-primary" type="button" onClick={() => switchMode(true)}>
        View in 3D
      </button>}
      {priority && preparation}
      {status?.dem && <TerrainSettings {...{settings, change, surveyCount, lidarIssue}} />}
      {!priority && preparation}
    </div>}
  </div>;
}

const directions = [
  ["up", 0, -90], ["right", 90, 0], ["down", 0, 90], ["left", -90, 0],
];

function Compass({ bearing, navigate }) {
  const drag = useRef(null);
  function angle(event, center) {
    return Math.atan2(event.clientY - center.y, event.clientX - center.x) * 180 / Math.PI;
  }
  function begin(event) {
    if (event.button !== 0 || !event.isPrimary) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    const center = { x: bounds.left + bounds.width / 2, y: bounds.top + bounds.height / 2 };
    drag.current = { center, angle: angle(event, center), bearing, moved: false };
    event.currentTarget.setPointerCapture(event.pointerId);
  }
  function rotate(event) {
    const start = drag.current;
    if (!start || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
    const delta = angle(event, start.center) - start.angle;
    if (!start.moved && Math.abs(delta) < 3) return;
    start.moved = true;
    navigate({ bearing: start.bearing - delta });
  }
  return <div className="terrain-compass">
    <button type="button" className="terrain-ring" aria-label="Reset north"
      title="Drag to rotate, click to face north or use the arrow keys"
      onPointerDown={begin} onPointerMove={rotate} onPointerCancel={() => { drag.current = null; }}
      onClick={(event) => {
        if (!event.detail || !drag.current?.moved) navigate({ bearing: 0 });
        drag.current = null;
      }}
      onKeyDown={(event) => {
        if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
          event.preventDefault();
          navigate({ bearing: bearing + (event.key === "ArrowLeft" ? -5 : 5) });
        }
      }}>
      <svg viewBox="0 0 100 100" aria-hidden="true" style={{ transform: `rotate(${-bearing}deg)` }}>
        {Array.from({ length: 31 }, (_, i) => <path key={i} d={i % 8 === 7 ? "M50 4v8" : "M50 6v3"}
          transform={`rotate(${(i + 1) * 11.25} 50 50)`} stroke="currentColor" strokeWidth="1.5" />)}
        <text x="50" y="13" textAnchor="middle" fill="var(--accent)" fontSize="13" fontWeight="700">N</text>
      </svg>
    </button>
    <div className="terrain-pan">
      {directions.map(([direction, x, y], i) => <button key={direction} type="button" className={direction}
        aria-label={`Pan ${direction}`} title={`Pan ${direction}`} onClick={() => navigate({ pan: [x, y] })}>
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" style={{ transform: `rotate(${90 * i}deg)` }}>
          <path d="M2 8l4-4 4 4" stroke="currentColor" strokeWidth="1.7" fill="none" strokeLinecap="round" />
        </svg>
      </button>)}
    </div>
  </div>;
}

export function TerrainNavigation({ camera, navigate, focalLength, onLensChange }) {
  const pitch = Math.round(camera?.pitch ?? 45);
  return <div className="terrain-navigation" role="group" aria-label="3D navigation">
    <Compass bearing={camera?.bearing ?? 0} navigate={navigate} />
    <div className="terrain-look">
      <label>
        <span className="terrain-row">Tilt <strong>{pitch}°</strong></span>
        <input aria-label="Map tilt" type="range" min="0" max="75" value={pitch}
          aria-valuetext={`${pitch} degrees`} onChange={(event) => navigate({ pitch: Number(event.target.value) })} />
      </label>
      <label title="Tilt the map to see depth. A wide lens enlarges the foreground. A long lens makes distant hills look closer.">
        <span className="terrain-row">Lens <strong>{focalLength} mm</strong></span>
        <input aria-label="Focal length" type="range" min={MIN_FOCAL_LENGTH} max={MAX_FOCAL_LENGTH}
          value={focalLength} aria-valuetext={`${focalLength} millimetres`}
          onChange={event => onLensChange(Number(event.target.value))} />
        <span className="terrain-row terrain-lens-scale" aria-hidden="true">Wide <span>Long</span></span>
      </label>
      <div>
        <button type="button" aria-label="Zoom out" title="Zoom out" onClick={() => navigate({ zoomBy: -1 })}>−</button>
        <button type="button" aria-label="Reset orientation" title="Reset orientation" onClick={() => navigate({ reset: true })}>
          <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" aria-hidden="true">
            <path d="M3 3v5h5M3 8a7 7 0 1 1 1 6" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
        <button type="button" aria-label="Zoom in" title="Zoom in" onClick={() => navigate({ zoomBy: 1 })}>+</button>
      </div>
    </div>
  </div>;
}
