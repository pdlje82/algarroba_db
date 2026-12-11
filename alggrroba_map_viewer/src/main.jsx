import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { MapPlayer } from "./map-player.js";
import { entryTitle, frameDescription, niceDate, timeline } from "./timeline.js";
import "./style.css";

async function getJSON(url, signal) {
  const response = await fetch(url, { signal });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Cannot open the local map archive.");
  return result;
}

const wait = (ms, signal) => new Promise((resolve, reject) => {
  const cancel = () => {
    clearTimeout(timer);
    reject(signal.reason);
  };
  const timer = setTimeout(() => {
    signal.removeEventListener("abort", cancel);
    resolve();
  }, ms);
  signal.addEventListener("abort", cancel, { once: true });
});

const monthOptions = Array.from({ length: 12 }, (_, index) =>
  [String(index + 1), new Intl.DateTimeFormat("en", { month: "long", timeZone: "UTC" })
    .format(new Date(Date.UTC(2020, index, 1)))]);

function MapPane({ ariaLabel, attach }) {
  const container = useRef(null);
  useEffect(() => attach(container.current), [attach]);
  return <div className="map-pane" aria-label={ariaLabel} ref={container} />;
}

function Station({ layer, go }) {
  return (
    <section className="station">
      <button onClick={go}>Find station on map</button>
      <table>
        <caption>Station observations</caption>
        <thead><tr><th>Date</th><th>Rain</th><th>Min–max</th></tr></thead>
        <tbody>
          {layer.days.map((row) => (
            <tr key={row.day}>
              <td>{niceDate(row.day)}</td><td>{row.rain_mm} mm</td>
              <td>{row.min_c}–{row.max_c} °C</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Legend({ archiveId, layer, entry, point, go }) {
  const values = entry?.frame?.values || layer.values;
  const download = "/api/archives/" + archiveId + "/values/" + layer.id + (entry?.frame?.asset ? "/" + entry.frame.asset : "");
  const sourceUrl = entry?.frame?.sourceUrl || layer.sourceUrl;
  return (
    <section className="legend" aria-label="Legend and source">
      <h3>{layer.title}</h3>
      {layer.resolution && <p className="resolution">{layer.resolution} source grid</p>}
      {layer.legend.length > 0 && (
        <ul className={"legend-values " + (layer.legend.length <= 8 && /^\-?\d/.test(layer.legend[0].text) ? "numeric" : "")}>
          {layer.legend.map(({ text, color }) => (
            <li key={text}><span style={{ backgroundColor: color }} />{text}</li>
          ))}
        </ul>
      )}
      <p>{layer.note}</p>
      {layer.kind === "station" && <Station layer={layer} go={go} />}
      {values && <p className="retained"><a href={download} download>Download analysis data</a>{values.crs ? " · EPSG " + values.crs : ""}</p>}
      {point && <p className="coordinates">{point.lat.toFixed(5)}° N, {Math.abs(point.lng).toFixed(5)}° {point.lng < 0 ? "W" : "E"}</p>}
      <a href={sourceUrl} target="_blank" rel="noreferrer">{layer.source} ↗</a>
    </section>
  );
}

function frameChoice(frame) {
  return frame.interval ? frame.captured + "-" + frame.interval : frame.asset;
}

function referenceLabel(frame) {
  const date = frame.label || niceDate(frame.captured);
  return frame.interval === "slot" ? date + " · " + frame.days + " days" : date;
}

function Viewer({ archiveId, manifest }) {
  const [layerId, setLayerId] = useState(manifest.defaultLayer || manifest.base);
  const [cadence, setCadence] = useState("slots");
  const [filter, setFilter] = useState("all");
  const [range, setRange] = useState({ from: "", through: "" });
  const [compare, setCompare] = useState(false);
  const [opacity, setOpacity] = useState(96);
  const [fps, setFps] = useState(4);
  const [loop, setLoop] = useState(true);
  const [point, setPoint] = useState(null);
  const [mainMap, setMainMap] = useState(null);
  const [leftMap, setLeftMap] = useState(null);
  const [error, setError] = useState("");
  const [playing, setPlaying] = useState(false);
  const [loading, setLoading] = useState(false);
  const [presented, setPresented] = useState(null);
  const [wanted, setWanted] = useState(null);
  const [pinned, setPinned] = useState(null);
  const [pinnedVisible, setPinnedVisible] = useState(null);
  const camera = useRef(null);
  const playbackDeadline = useRef(0);
  const maps = useRef({ main: null, left: null });

  const layer = manifest.layers.find((item) => item.id === layerId);
  const series = useMemo(() => timeline(layer, manifest, { cadence, filter, ...range }), [layer, manifest, cadence, filter, range]);
  const observed = useMemo(() => series.filter((entry) => entry.frame && entry.status !== "reused"), [series]);
  const dateChoices = useMemo(() => {
    const choices = new Map(layer.frames.map((frame) => [frame.captured + "_" + (frame.interval || ""), frame]));
    return [...choices.values()].sort((a, b) => a.captured.localeCompare(b.captured));
  }, [layer]);
  const position = presented?.series === series ? presented.index : -1;
  const entry = series[position];

  const attach = useMemo(() => {
    function pane(name, setMap) {
      return (node) => {
        let map;
        try {
          map = new MapPlayer(node, archiveId, manifest, {
            camera: camera.current,
            onMove(next) {
              camera.current = next;
              const other = maps.current[name === "main" ? "left" : "main"];
              other?.sync(next);
            },
            onPoint: setPoint,
            onError: setError,
          });
        } catch (reason) {
          setError(reason.message);
          return;
        }
        maps.current[name] = map;
        setMap(map);
        return () => {
          map.close();
          maps.current[name] = null;
          setMap(null);
        };
      };
    }
    return { main: pane("main", setMainMap), left: pane("left", setLeftMap) };
  }, [archiveId, manifest]);

  useEffect(() => {
    setPlaying(false);
    setPresented(null);
    const latest = series.findLastIndex((item) => item.frame);
    setWanted(latest === -1 ? (series.length ? series.length - 1 : null) : latest);
  }, [series]);

  useEffect(() => {
    mainMap?.setOpacity(opacity / 100);
    leftMap?.setOpacity(opacity / 100);
  }, [opacity, mainMap, leftMap]);

  useEffect(() => {
    setPinned(null);
    setPinnedVisible(null);
  }, [layerId]);

  useEffect(() => {
    if (!leftMap || !compare) return;
    const controller = new AbortController();
    const frame = dateChoices.find((item) => frameChoice(item) === pinned) || dateChoices[0];
    leftMap.stage(frame, controller.signal).then(async (commit) => {
      controller.signal.throwIfAborted();
      await commit();
      controller.signal.throwIfAborted();
      setPinnedVisible(frame);
    }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [leftMap, compare, pinned, dateChoices]);

  useEffect(() => {
    if (!mainMap) return;
    if (series.length === 0) {
      const controller = new AbortController();
      mainMap.stage(null, controller.signal).then((clear) => {
        if (!controller.signal.aborted) clear();
      }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
      setLoading(false);
      return () => controller.abort();
    }
    let next = wanted;
    if (next === null && playing) {
      next = position + 1;
      while (series[next]?.status === "unprepared") next += 1;
      if (next >= series.length) {
        if (!loop) {
          setPlaying(false);
          return;
        }
        next = series.findIndex((item) => item.status !== "unprepared");
      }
    }
    if (next === null || !series[next]) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(wanted !== null);
    const duration = 1000 / fps;
    const now = performance.now();
    const deadline = playbackDeadline.current > now - duration ? playbackDeadline.current + duration : now + duration;
    const delay = Math.max(0, deadline - now);
    const buffering = playing && wanted === null ? setTimeout(() => setLoading(true), delay + 70) : null;
    Promise.all([
      mainMap.stage(series[next].frame, signal),
      wanted === null ? wait(delay, signal) : Promise.resolve(),
    ]).then(async ([commit]) => {
      signal.throwIfAborted();
      await commit();
      signal.throwIfAborted();
      playbackDeadline.current = wanted === null ? deadline : 0;
      setPresented({ series, index: next });
      setWanted(null);
      setLoading(false);
      setError("");
    }).catch((reason) => {
      if (!signal.aborted) {
        setPlaying(false);
        setLoading(false);
        setError(reason.message);
      }
    }).finally(() => clearTimeout(buffering));
    return () => {
      controller.abort();
      clearTimeout(buffering);
    };
  }, [series, position, wanted, playing, mainMap, fps, loop]);

  function chooseLayer(id) {
    setPlaying(false);
    setPoint(null);
    setRange({ from: "", through: "" });
    setFilter("all");
    setCadence("slots");
    setLayerId(id);
  }

  function seek(index) {
    setPlaying(false);
    setWanted(Math.max(0, Math.min(series.length - 1, index)));
  }

  function togglePlay() {
    if (series.length < 2) return;
    playbackDeadline.current = 0;
    if (playing) {
      setPlaying(false);
    } else {
      if (position === series.length - 1) setWanted(series.findIndex((item) => item.status !== "unprepared"));
      setPlaying(true);
    }
  }

  useEffect(() => {
    function keyDown(event) {
      if (event.code !== "Space" || event.repeat || event.target !== document.body) return;
      event.preventDefault();
      togglePlay();
    }
    window.addEventListener("keydown", keyDown);
    return () => window.removeEventListener("keydown", keyDown);
  });

  const groups = [...new Set(manifest.layers.map((item) => item.group))].sort((a, b) => {
    const order = ["Vegetation and ecosystem condition", "Water, moisture and climate", "Landscape, terrain and soils", "Reference maps"];
    return order.indexOf(a) - order.indexOf(b);
  });
  const dynamic = layer.kind === "satellite" || layer.kind === "weather";
  const playable = dynamic || layer.kind === "event";
  const shown = entryTitle(entry, layer);
  const calendarLabel = cadence === "slots" && filter === "all" ? "Playback date" : "Date";

  return (
    <div className="workspace">
      <aside className="sidebar">
        <h2>Map layers</h2>
        <div className="layer-list">
          {groups.map((group) => (
            <section key={group} className="layer-group">
              <h3>{group}</h3>
              {manifest.layers.filter((item) => item.group === group).map((item) => (
                <button key={item.id} className={"layer-button " + (layerId === item.id ? "selected" : "")}
                  onClick={() => chooseLayer(item.id)} aria-pressed={layerId === item.id}>
                  <span className={"layer-mark " + item.kind} aria-hidden="true" />
                  <span>{item.title}</span>
                </button>
              ))}
            </section>
          ))}
        </div>
        <Legend archiveId={archiveId} layer={layer} entry={entry} point={point} go={() => mainMap?.bookmark(layer.position, 14)} />
      </aside>

      <main className="viewer">
        <div className="map-tools">
          <div className="map-tools-left">
            <button onClick={() => mainMap?.fit()}>Fit area</button>
            {manifest.bookmarks?.map((mark) => <button key={mark.label} onClick={() => mainMap?.bookmark(mark.position, mark.zoom)}>{mark.label}</button>)}
          </div>
          <div className="map-tools-right">
            <label className="opacity">Opacity <input type="range" min="0" max="100" value={opacity} aria-label="Layer opacity" onChange={(event) => setOpacity(Number(event.target.value))} /></label>
            <button className={compare ? "active" : ""} onClick={() => setCompare(!compare)} aria-pressed={compare} disabled={dateChoices.length < 2}>Compare dates</button>
          </div>
        </div>

        <div className={"maps " + (compare ? "split" : "")}>
          {compare && (
            <section className="map-panel" aria-label="Reference date map">
              <MapPane ariaLabel="Reference map" attach={attach.left} />
              <div className="map-label reference">
                <label>Reference date
                  <select value={pinned || (dateChoices[0] ? frameChoice(dateChoices[0]) : "")} aria-label="Reference date" onChange={(event) => setPinned(event.target.value)}>
                    {dateChoices.map((frame) => <option value={frameChoice(frame)} key={frameChoice(frame)}>{referenceLabel(frame)}</option>)}
                  </select>
                </label>
                {pinnedVisible && <div className="capture-note">Showing {referenceLabel(pinnedVisible)}</div>}
              </div>
            </section>
          )}
          <section className="map-panel" aria-label="Playback map">
            <MapPane ariaLabel="Map" attach={attach.main} />
            <div className={"map-label " + (entry?.status === "reused" ? "reused" : "")}>
              {dynamic && entry?.date && <span className="map-date-label">{calendarLabel}{entry.partial ? " · provisional" : ""}</span>}
              <strong data-testid="display-date">{shown}</strong>
              <div className="capture-note" data-testid="capture-note">{frameDescription(entry, layer)}</div>
            </div>
            {loading && <div className="map-status" role="status">Loading map tiles</div>}
          </section>
        </div>

        {error && <div className="error" role="alert">{error} <button onClick={() => seek(wanted ?? Math.max(position, 0))}>Retry date</button></div>}
        {playable && (
          <section className="timeline" aria-label="Timeline">
            <div className="timeline-tools">
              <div className="transport">
                <button onClick={() => seek(position - 1)} disabled={position <= 0} title="Previous frame" aria-label="Previous frame">‹</button>
                <button className="play" onClick={togglePlay} disabled={series.length < 2}>{playing ? "Pause" : "Play"}</button>
                <button onClick={() => seek(position + 1)} disabled={position >= series.length - 1 || !series.length} title="Next frame" aria-label="Next frame">›</button>
                <label className="loop"><input type="checkbox" checked={loop} onChange={(event) => setLoop(event.target.checked)} /> Loop</label>
              </div>
              <label className="speed">Speed
                <input type="range" min="1" max="12" value={fps} aria-label="Playback speed" onChange={(event) => setFps(Number(event.target.value))} />
                <span>{fps} fps</span>
              </label>
              {dynamic && (
                <div className="filters">
                  <select aria-label="Timeline cadence" value={filter === "all" ? cadence : layer.kind === "weather" ? "daily" : "captures"} disabled={filter !== "all"} onChange={(event) => setCadence(event.target.value)}>
                    <option value="slots">Twice weekly</option>
                    <option value={layer.kind === "weather" ? "daily" : "captures"}>{layer.kind === "weather" ? "Daily weather" : "Capture dates"}</option>
                  </select>
                  <select aria-label="Season or month" value={filter} onChange={(event) => setFilter(event.target.value)}>
                    <option value="all">All months</option>
                    {["winter", "spring", "summer", "autumn"].map((item) => <option value={item} key={item}>{item[0].toUpperCase() + item.slice(1)}</option>)}
                    {monthOptions.map(([value, name]) => <option value={value} key={value}>{name} across years</option>)}
                  </select>
                </div>
              )}
            </div>
            <input className="scrubber" type="range" min="0" max={Math.max(0, series.length - 1)} value={Math.max(0, wanted ?? position)} disabled={series.length < 2}
              aria-label="Timeline position" aria-valuetext={entry?.date || "No date"} onChange={(event) => seek(Number(event.target.value))} />
            <div className="timeline-footer">
              <div className="range">
                <label>From <input type="date" aria-label="Start date" value={range.from} onChange={(event) => setRange({ ...range, from: event.target.value })} /></label>
                <label>To <input type="date" aria-label="End date" value={range.through} onChange={(event) => setRange({ ...range, through: event.target.value })} /></label>
              </div>
              <span>{series.length.toLocaleString()} {dynamic ? "frames" : "dates"}{layer.kind === "satellite" ? " · " + observed.length + " new captures" : ""}</span>
              <span>{niceDate(series.at(-1)?.date)}</span>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}

function App() {
  const [archives, setArchives] = useState(null);
  const [archiveId, setArchiveId] = useState("");
  const [loaded, setLoaded] = useState(null);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    getJSON("/api/archives", controller.signal).then(({ archives: items }) => {
      setArchives(items);
      const preferred = items.find((item) => item.id === "al20" && item.satelliteCaptures > 1)
        || items.find((item) => item.satelliteCaptures > 1) || items[0];
      setArchiveId((current) => items.some((item) => item.id === current) ? current : preferred?.id || "");
    }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [reload]);
  useEffect(() => {
    if (!archiveId) {
      setLoaded(null);
      return;
    }
    const controller = new AbortController();
    setError("");
    getJSON("/api/archives/" + archiveId, controller.signal).then((manifest) => setLoaded({ id: archiveId, manifest }))
      .catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [archiveId, reload]);

  return (
    <div className="app">
      <header className="header">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true"><i /><i /><i /></div>
          <div><p>Algarroba</p><h1>Landscape time-lapse</h1></div>
        </div>
        <div className="archive-tools">
          {archives?.length > 0 && <label>Map area <select aria-label="Map area" value={archiveId} onChange={(event) => setArchiveId(event.target.value)}>
            {archives.map((archive) => <option key={archive.id} value={archive.id}>{archive.title}</option>)}
          </select></label>}
          <span className="offline"><i /> Local archive</span>
          <button onClick={() => setReload(reload + 1)} title="Read the latest locally prepared archive">Reload archive</button>
        </div>
      </header>
      {error && <p className="app-message" role="alert">{error}</p>}
      {!archives && !error && <p className="app-message">Opening the local map archive…</p>}
      {archives?.length === 0 && <section className="app-message"><h2>Prepare a map archive</h2><p>Run a preparation command from the viewer folder, then reload the archive.</p></section>}
      {loaded && loaded.id === archiveId && (
        <>
          <div className="coverage">{loaded.manifest.subtitle}</div>
          <Viewer key={loaded.id + "_" + loaded.manifest.revision} archiveId={loaded.id} manifest={loaded.manifest} />
        </>
      )}
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
