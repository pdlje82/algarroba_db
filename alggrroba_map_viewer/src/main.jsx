import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { terms, hintTerms } from "./terms.jsx";
import { termTitle } from "./glossary.js";
import { ImportPanel } from "./import-panel.jsx";
import { MapImportProvider } from "./map-imports.jsx";
import { LayerList } from "./layer-guide.jsx";
import { gridLabel } from "./layer-descriptions.js";
import { MapDatePanel } from "./map-date-panel.jsx";
import { MapNoteEditor, MapNotesMenu, useMapNotes } from "./map-notes.jsx";
import { MapToolbar } from "./map-toolbar.jsx";
import { TerrainToolbar, TerrainNavigation } from "./TerrainControls.jsx";
import { CameraPositions } from "./CameraPositions.jsx";
import { useTerrain } from "./use-terrain.js";
import { terrainSurveys } from "./terrain-elevation.js";
import { osmReference } from "./terrain-osm.js";
import { imageryReference } from "./online-imagery.js";
import { TimelineInterval, allYears } from "./timeline-interval.jsx";
import { MapPlayer, mapSymbolColors } from "./map-player.js";
import { ImageryPreview, RasterPreview } from "./raster-preview.jsx";
import { MAX_LIVE_FPS, MAX_PLAYBACK_FPS, playCachedTimeline } from "./playback-cache.js";
import {
  coveragePercent, entryTitle, frameDescription, hasSatelliteGaps, isPlayableEntry, isSparseLandsatFrame,
  MIN_LANDSAT_PLAYBACK_COVERAGE, nextPlayableIndex, niceDate, timeline, upcomingFrames,
} from "./timeline.js";
import { useWildfires, WildfireMapLabel, WildfirePanel, WildfireToggle } from "./wildfires.jsx";
import { firesInWindow, wildfireDay } from "./wildfire-timeline.js";
import "./style.css";
import "./viewer-theme.css";
import { closestDate, monthlyId, pilots, readPreferences, scopedLayer, storePreferences } from "./eco.js";
import { Icon, FieldLibrary } from "./eco-sidebar.jsx";
import { useResults, SwipeHandle, ResultKeys } from "./result-controls.jsx";
import { ResultMaps } from "./result-map.jsx";
import { useGador } from "./gador-overlays.jsx";
import { restorationColors } from "./restoration-map.js";
import { AnalysisDock } from "./eco-analysis.jsx";
import { calculationFor } from "./calculated-layers.js";
import "./eco.css";
import { RainSelector } from "./rain-selector.jsx";
import { FogTools, FogLocations, useFog } from "./fog-tools.jsx";
import { canProfile, fogProbes, fogScopeKey, quantities, withFog } from "./fog.js";
import { useSitePair } from "./analysis-location.jsx";
import { atmosphereReading, initialAtmosphere, withAtmosphere } from "./atmosphere.js";
import { AtmosphereTools } from "./atmosphere-tools.jsx";
import { initialClimate, liveRainLayers, rainSetting } from "./rain-live.js";
import { MapTools, PixelInspector, ToolIcon } from "./pixel-inspector.jsx";
import { SavedProbes, RegionBadge } from "./saved-probes.jsx";
import { NoteSymbol } from "./note-symbol.jsx";
import { showReadings } from "./probe-values.js";
import { SlopeMenu, splitTerrain, useSurface, useSlopeOverlay } from "./slope-filter.jsx";
import { allTerrain, restricted } from "./landscape.js";
import "./map-tools.css";
import "./field-layout.css";
import "./panel-dock.css";
import { StudyPreview } from "./study-preview.jsx";
import { regionalManifest, selectedNotes } from "./regional.js";
import { dynamicsFrameText } from "./regional-dynamics.js";
import { useDynamics, useUpdatedLayers } from "./use-dynamics.js";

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

function vegetationOrder({ id }) {
  if (id === "ndvi") return 0;
  return id.startsWith("ndvi-") ? 1 : 2;
}

function layerGroups(manifest, archiveId) {
  const listed = [...(manifest.layerCatalog ?? []), ...manifest.layers];
  if (archiveId === "andarax" && manifest.contextMap) listed.push(imageryReference, osmReference);
  const layers = new Map(listed.map((item) => [item.id, item]));
  const groups = new Map();
  for (const layer of layers.values()) {
    if (layer.id === "eco-hatch") continue;
    if (!groups.has(layer.group)) groups.set(layer.group, []);
    groups.get(layer.group).push(layer);
  }
  const vegetation = "Vegetation and ecosystem condition";
  groups.get(vegetation)?.sort((a, b) => vegetationOrder(a) - vegetationOrder(b));
  const order = ["Reference maps", vegetation, "Water, moisture and climate", "Landscape, terrain and soils"];
  return [...groups].sort(([first], [second]) => order.indexOf(first) - order.indexOf(second));
}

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

function GapQuality({ policy, quality, showDataAge }) {
  const classes = quality && [
    ["Observed that day", quality.observed],
    [`Earlier, up to ${policy.freshDays} days`, quality.carried],
    [`Earlier, over ${policy.freshDays} days`, quality.stale, policy.staleColor],
    ["Later date used for the start", quality.seeded, policy.seedColor],
    ["No observation", quality.missing],
  ];
  return <>
    {classes && <dl className="gap-quality" aria-label="Pixel sources">
      {classes.map(([label, pixels, color]) => <div key={label}>
        <dt>{showDataAge && color && <i style={{ backgroundColor: color }} />}{label}</dt>
        <dd>{(100 * pixels / quality.areaPixels).toFixed(1)}%</dd>
      </div>)}
    </dl>}
    <p>The analysis GeoTIFF includes each pixel’s source date.</p>
  </>;
}

function GapMapKey({ policy, quality, showDataAge }) {
  if (!policy || !quality || !(quality.seeded || quality.stale)) return null;
  const percent = (count) => (100 * count / quality.areaPixels).toFixed(1) + "%";
  return <div className="gap-map-key">
    {quality.seeded > 0 && <span>{showDataAge && <i style={{ backgroundColor: policy.seedColor }} />}
      {percent(quality.seeded)} from later dates</span>}
    {quality.stale > 0 && <span>{showDataAge && <i style={{ backgroundColor: policy.staleColor }} />}
      {percent(quality.stale)} over {policy.freshDays} days old</span>}
  </div>;
}

function NdviQuality({ quality }) {
  if (!quality) return null;
  const classes = [["Observed in the window", quality.observed], ["Interpolated", quality.estimated], ["Missing", quality.missing]];
  if (quality.uncalibrated > 0) classes.push(["Observed without a validated sensor link", quality.uncalibrated]);
  return <dl className="gap-quality" aria-label="NDVI pixel evidence">
    {classes.map(([label, count]) => <div key={label}>
      <dt>{label}</dt><dd>{(100 * count / quality.areaPixels).toFixed(1)}%</dd>
    </div>)}
  </dl>;
}

const tickDate = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

function timelineQuantity(value, unit) {
  return value.toLocaleString() + " " + unit + (value === 1 ? "" : "s");
}

function timelineTicks(series) {
  if (series.length < 2) return [];
  const last = series.length - 1;
  if (series[0].frame?.fog) {
    const steps = Math.min(4, last);
    return Array.from({length:steps+1}, (_,i) => Math.round(i*last/steps)).map(i =>
      ({label:series[i].frame.tick,position:i*100/last})).filter((v,i,a)=>a.findIndex(t=>t.label===v.label)===i);
  }
  const spansYears = series[0].date.slice(0, 4) !== series[last].date.slice(0, 4);
  const labelAt = (index) => spansYears
    ? series[index].date.slice(0, 4)
    : tickDate.format(new Date(series[index].date));
  const endLabel = labelAt(last);
  const ticks = [{ label: labelAt(0), position: 0 }];
  const intervals = Math.min(4, last);
  for (let i = 1; i < intervals; i += 1) {
    const index = Math.round(i * last / intervals);
    const label = labelAt(index);
    if (label !== ticks.at(-1).label && label !== endLabel) {
      ticks.push({ label, position: 100 * index / last });
    }
  }
  if (endLabel !== ticks.at(-1).label) ticks.push({ label: endLabel, position: 100 });
  return ticks;
}

function MonthAndDay({ value, onChange, monthOnly = false }) {
  const [month, day] = value.split("-").map(Number);
  const daysIn = (number) => new Date(Date.UTC(2000, number, 0)).getUTCDate();
  const part = (number) => String(number).padStart(2, "0");
  return <>
    <select aria-label="Comparison month" value={month} onChange={(event) => {
      const next = Number(event.target.value);
      onChange(part(next) + "-" + part(monthOnly ? 15 : Math.min(day, daysIn(next))));
    }}>
      {monthOptions.map(([index, name]) => <option value={index} key={index}>{name}</option>)}
    </select>
    {!monthOnly && <select aria-label="Comparison day" value={day} onChange={(event) => onChange(part(month) + "-" + part(event.target.value))}>
      {Array.from({ length: daysIn(month) }, (_, index) => <option key={index + 1}>{index + 1}</option>)}
    </select>}
  </>;
}

const hlsSources = {
  earthdata: { name: "NASA Earthdata (LP DAAC)", url: "https://hls.gsfc.nasa.gov/data-access-and-tools/" },
  "public-mirror": { name: "Microsoft Planetary Computer", url: "https://planetarycomputer.microsoft.com/dataset/group/hls2" },
};

const monthlyMapViews = [
  ["ndvi", "Monthly NDVI"],
  ["difference", "Seasonal difference"],
  ["observed", "Observed only"],
  ["evidence", "Evidence"],
];

function MapScale({ stops }) {
  if (!stops?.length || stops.length > 9 || !stops.every(s => /^[-−+]?\d/.test(s.text))) return null;
  return <div className="map-value-scale" aria-label="Map colour scale">
    <div style={{ background: "linear-gradient(to right," + stops.map(s => s.color).join(",") + ")" }}/>
    <div>{stops.map(s => <span key={s.text}>{s.text}</span>)}</div>
  </div>;
}

function Legend({ archiveId, layer, entry, go, showDataAge, references, monthlyView, historyOverlap }) {
  const values = !layer?.outside && (entry?.frame?.values || layer?.values);
  const asset = entry?.frame?.asset ?? (layer?.weatherDays && layer.frames[0].asset);
  const download = layer && "/api/archives/" + (entry?.frame?.localArchive ?? archiveId) + "/values/" + layer.id + (asset ? "/" + asset : "");
  const historical = entry?.frame?.interval === "month";
  const monthly = layer?.ndviSeries?.cadence === "monthly";
  const hlsProvider = layer?.ndviSeries?.hlsProvider;
  const hlsAccess = hlsSources[layer?.ndviSeries?.sourceArchive]
    ?? (hlsProvider === "NASA Earthdata" ? hlsSources.earthdata : hlsProvider === "public mirror" ? hlsSources["public-mirror"] : null);
  const sourceUrl = (historical && layer?.historicalSourceUrl) || entry?.frame?.sourceUrl || layer?.sourceUrl;
  if (!layer && !references.length) return null;
  return (
    <section className="legend" aria-label="Legend and source">
      {layer && <>
        <h3>{terms(layer.title)}</h3>
        {layer.atmosphere ? <p className="resolution">5.5 km CERRA weather · {layer.atmosphere.settings.mode === "terrain"
          ? (layer.atmosphere.settings.region ? "30 m" : "490 m") + " terrain" :
          layer.atmosphere.settings.mode === "grid" ? "nearest grid point" : "interpolated"}</p> :
          layer.resolution && <p className="resolution">{gridLabel(layer.resolution)} source grid</p>}
        {(layer.ndviSeries?.views?.[monthlyView]?.legend ?? layer.legend).length > 0 && (
          <ul className={"legend-values " + (monthlyView !== "evidence" && layer.legend.length <= 8 && /^\-?\d/.test(layer.legend[0].text) ? "numeric" : "")}>
            {(layer.ndviSeries?.views?.[monthlyView]?.legend ?? layer.legend).map(({ text, color }) => (
              <li key={text}><span style={{ backgroundColor: color }} />{terms(text)}</li>
            ))}
          </ul>
        )}
        {entry?.frame?.historySources?.length > 0 && <p><strong>{entry.frame.year} sources</strong><br />
          {terms(entry.frame.historySources.join(" · "))}</p>}
        {entry?.frame?.proxyCoverage > 0 && <p>Median height only · {coveragePercent(entry.frame.proxyCoverage)} of mainland.
          These cells rely on modelled vegetation height, which can include shrubs.</p>}
        <p>{terms(layer.note)}</p>
        {layer.gapFill && <GapQuality policy={layer.gapFill} quality={entry?.frame?.gapQuality} showDataAge={showDataAge} />}
        {layer.ndviSeries && !layer.outside && <>
          {layer.archiveScope && <strong>Pixel statistics · original Andarax area only</strong>}
          <NdviQuality quality={entry?.frame?.ndviQuality} />
          {historical && entry.frame.sourceDates && <p>{entry.frame.sourceDates.length} clear acquisition dates in this month
            {entry.frame.sourceDates.length > 0 ? " · " + entry.frame.sourceDates.map(niceDate).join(", ") : "."}</p>}
          {historyOverlap?.pairs.length > 0 && <p>2017 overlap check across {historyOverlap.pairs.length} pairs · mean Landsat minus Sentinel-2 {terms("NDVI")} {historyOverlap.mean.toFixed(3)}.
            <br /><a href="/api/archives/andarax/validation/ndvi-history" download="landsat-sentinel-overlap.json">Download Landsat overlap check</a></p>}
          {(!historical || layer.ndviSeries.cadence === "monthly") && <p><a href={`/api/archives/${archiveId}/validation/${layer.id}`} download>{hintTerms("Download NDVI validation report")}</a></p>}
        </>}
        {layer.kind === "station" && <Station layer={layer} go={go} />}
        {values && <p className="retained"><a href={download} download>{layer.dynamicsScope || layer.regionalNdvi || layer.regionalMoisture ? "Download original area only" : "Download analysis data"}</a>{values.crs ? " · EPSG " + values.crs : ""}</p>}
        {monthly ? <p>
          <a href="https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2" target="_blank" rel="noreferrer">{hintTerms("USGS Landsat")} ↗</a>
          {" · "}
          <a href="https://element84.com/geospatial/introducing-earth-search-v1-new-datasets-now-available/" target="_blank" rel="noreferrer">Copernicus Sentinel-2 ↗</a>
          {" · "}
          <a href={sourceUrl} target="_blank" rel="noreferrer">{hintTerms("NASA HLS")} ↗</a>
        </p> : <a href={sourceUrl} target="_blank" rel="noreferrer">{hintTerms(entry?.frame?.historySources
          ? "CSIC forest catalogue" : entry?.frame?.dataSource || layer.source)} ↗</a>}
        {hlsAccess && <p>{terms("HLS")} downloads for this build via <a href={hlsAccess.url} target="_blank" rel="noreferrer">{hintTerms(hlsAccess.name)} ↗</a></p>}
      </>}
      {references.map((reference) => <p key={reference.id}>{terms(reference.title)} <a href={reference.sourceUrl}
        target="_blank" rel="noreferrer">{hintTerms(reference.source)} ↗</a></p>)}
    </section>
  );
}

// Mount at most one year's daily options even for decades of climate records.
function WeatherReference({choices, reference, automatic, syncWeather, pinned, setPinned}) {
  const [pickedYear, setYear] = useState("");
  const byYear = useMemo(() => {
    const groups = new Map();
    for (const frame of choices) {
      const year = frame.captured.slice(0,4);
      if (!groups.has(year)) groups.set(year,[]);
      groups.get(year).push(frame);
    }
    return groups;
  }, [choices]);
  const year = byYear.has(pickedYear) ? pickedYear :
    reference?.captured.slice(0,4) || byYear.keys().next().value;
  const frames = byYear.get(year) || [];
  return <>
    <label>Reference year
      <select aria-label="Reference year" value={year || ""} disabled={!frames.length} onChange={event=>{
        const next = event.target.value;
        const dates = byYear.get(next);
        const sameDay = dates.find(f=>f.captured.slice(5) === reference?.captured.slice(5));
        setYear(next);
        setPinned(frameChoice(sameDay || dates[0]));
      }}>
        {[...byYear.keys()].map(y=><option key={y}>{y}</option>)}
      </select>
    </label>
    <label>Reference date
      <select aria-label="Reference date" value={reference && (!automatic || pinned) ? frameChoice(reference) : ""}
        disabled={!frames.length} onChange={event=>{
          setYear("");
          setPinned(event.target.value || null);
        }}>
        {automatic && <option value="">{syncWeather ? "Match the same period" : "Nearest available date"}</option>}
        {frames.map(f=><option key={frameChoice(f)} value={frameChoice(f)}>{referenceLabel(f)}</option>)}
      </select>
    </label>
    {!reference && <div className="capture-note">No weather data for this period.</div>}
  </>;
}

function frameChoice(frame) {
  return frame.interval ? frame.captured + "-" + frame.interval : frame.asset;
}

function referenceLabel(frame) {
  if (frame.vegetationPeriod) return frame.vegetationPeriod;
  if (frame.fog) return frame.label;
  if (frame.periodStart && frame.periodEnd) return niceDate(frame.periodStart) + " to " + niceDate(frame.periodEnd);
  const date = frame.label || niceDate(frame.captured);
  return frame.interval === "slot" && frame.days > 1 ? date + " · " + frame.days + " days" : date;
}

const wildfireSymbols = [
  { label: "Official fire perimeter", detail: "Solid red outline", color: mapSymbolColors.fire },
  { label: "Provisional fire perimeter", detail: "Dashed red outline from a satellite record",
    color: mapSymbolColors.fire, shape: "dashed" },
  { label: "Active fire", detail: "Gold outline on fire dates or during a playback alert", color: mapSymbolColors.activeFire, shape: "thick" },
  { label: "Selected fire", detail: "Thicker red outline for the fire you’re browsing", color: mapSymbolColors.fire, shape: "thick" },
  { label: "Reported fire location", detail: "Red dot for a point report", color: mapSymbolColors.fire, shape: "point" },
  { label: "Flame marker", detail: "Playback alert or the fire you selected", shape: "flame" },
];

function MapSymbols({ manifest, gador }) {
  const symbols = [
    ...(manifest.wildfires ? wildfireSymbols : []),
    ...(gador ? [
      { label: "Historical plantation stands", detail: "Reconstructed from the forest inventory. Planting dates are unknown.", color: restorationColors.plantations, shape: "dashed" },
      { label: "Planting location", detail: "A named site or nearby landmark", color: restorationColors.projects, shape: "point" },
      { label: "Post-fire landmark", detail: "Cerro de Sacromonte", color: restorationColors.restoration, shape: "point" },
      { label: "Reconstructed fire overlap", detail: "The burn inside three public forests. The work boundaries are unknown.", color: restorationColors.restoration, shape: "dotted" },
    ] : []),
    ...(!manifest.boundaryPreview ? [{ label: "Study area boundary", color: mapSymbolColors.study,
      shape: manifest.contextMap ? "line" : "dashed" }] : []),
    { label: "Saved probe", detail: "Gold pin with a reading when paused or playing at up to 4 fps", color: mapSymbolColors.marker, shape: "pin" },
    { label: "Region of interest", detail: "Turquoise polygon badge and outline, dashed while drawing", color: mapSymbolColors.region, shape: "region" },
  ];
  return (
    <details className="map-symbols">
      <summary>Map symbols</summary>
      <dl>
        {symbols.map(({ label, detail, color, shape = "line" }) => (
          <div key={label}>
            <dt><span className="map-symbol" data-shape={shape} aria-hidden="true"
              style={{ "--symbol-color": color }}>{shape === "region" || shape === "pin"
                ? <NoteSymbol region={shape === "region"} /> : shape === "flame" ? "🔥" : ""}</span>{label}</dt>
            {detail && <dd>{detail}</dd>}
          </div>
        ))}
      </dl>
    </details>
  );
}

function BoundaryReview({ preview }) {
  return <section className="boundary-review" aria-label="Boundary draft legend">
    <h2>Review the boundary</h2>
    <p className="boundary-legend"><i /> Proposed area · {Math.round(preview.squareKilometres).toLocaleString()} km²</p>
    <p className="boundary-legend previous"><i /> Original AL20 boundary</p>
    {preview.southSlope && <p className="boundary-legend slopes"><i /> Upper Gádor slopes kept for review</p>}
    {preview.notes.map((note) => <p key={note}>{note}</p>)}
  </section>;
}

function playableDay(entry, layer, manifest) {
  if (entry?.frame?.composite) return entry.frame.periodEnd;
  return layer?.kind === "static" || layer?.kind === "station" || !layer ? manifest.end : wildfireDay(entry);
}

function Navigation({ player, focalLength, onLensChange }) {
  const [camera, setCamera] = useState(() => player.camera());
  useEffect(() => {
    const update = () => setCamera(player.camera());
    player.map.on("move", update);
    update();
    return () => player.map.off("move", update);
  }, [player]);
  return <TerrainNavigation camera={camera} navigate={change => player.terrain.navigate(change)}
    focalLength={focalLength} onLensChange={onLensChange} />;
}

function Viewer({ archiveId, manifest, groups, preferredLayers, showContext, setShowContext, cameras, terrain, previewOpen }) {
  const terrainAvailable = archiveId === "andarax" && manifest.contextMap;
  const ecology = archiveId === "andarax";
  const [session] = useState(() => {
    const saved = ecology ? readPreferences() : {};
    if (manifest.regional && saved.regionKey !== manifest.regional.key)
      return { ...saved, camera: null, selection: "region", eventId: null };
    return saved;
  });
  const [metricRequest, setMetricRequest] = useState(null);
  const [timeOptions, setTimeOptions] = useState(false);
  const [panel, setPanel] = useState("");
  const [terrainLink,setTerrainLink] = useState(() =>
    ecology ? new URLSearchParams(location.search).get("terrain") : null);
  const [fieldRequest, setFieldRequest] = useState(null);
  const [swipePosition, setSwipePosition] = useState(50);
  const [terrainReading, setTerrainReading] = useState(null);
  const localReading = panel === "lidar" && terrainReading;
  const [editorId, setEditorId] = useState(null);
  const [preparation, setPreparation] = useState(null);
  const [studyId, setStudyId] = useState(session.eventId || pilots[0]);
  // Discard temporary click probes left by earlier builds.
  const [selection, setSelection] = useState(session.selection === "pixel" ? "" : session.selection || "");
  const [inspect, setInspect] = useState(false);
  const onFreeze = useRef(null);
  const [terrainFilter, setTerrainFilter] = useState(allTerrain);
  const [maskStyle, setMaskStyle] = useState("dim");
  const [slopeMenu, setSlopeMenu] = useState(false);
  const [terrainCompare, setTerrainCompare] = useState(false);
  const terrainAnchor = useRef(null);
  const filtered = restricted(terrainFilter);
  const surface = useSurface(ecology && (inspect || slopeMenu || filtered || terrainCompare));
  const filters = useMemo(() => splitTerrain(terrainFilter, terrainCompare), [terrainFilter, terrainCompare]);
  const [compareLayerId, setCompareLayerId] = useState("");
  const [hatch, setHatch] = useState(session.hatch ?? false);
  const hatchFrames = manifest.layers.find(l => l.id === "eco-hatch")?.frames;
  const [climate, setClimate] = useState(() => initialClimate(manifest, readPreferences(rainSetting)));
  const [playing, setPlaying] = useState(false);
  const {status:dynamicsStatus, snapshot} = useDynamics(manifest.regional,playing,getJSON);
  const notes = useMapNotes(session.selection);
  const analysisNote = notes.active;
  // An empty id asks area-only tools to wait for a polygon when the starting site is a probe.
  const analysisRegion = analysisNote && (analysisNote.geometry.type==="Polygon" ? analysisNote.id : "");
  const fogRegions = useMemo(() => notes.saved.filter(n => n.geometry.type === "Polygon"), [notes.saved]);
  const fog = useFog(manifest, fogRegions);
  const [localSetup, setLocalSetup] = useState(false);
  const [weatherSettings, setWeatherSettings] = useState(initialAtmosphere);
  const weatherKey = fogScopeKey({source:"cerra",region:weatherSettings.region}, fogRegions);
  const [weatherPlan, setWeatherPlan] = useState(null);
  const publishWeather = useCallback(info => setWeatherPlan(prev => {
    if (!info) return null;
    if (prev?.key === weatherKey && prev.info.scope === info.scope &&
        prev.info.history?.revision === info.history?.revision && prev.info.job?.state === info.job?.state &&
        prev.info.job?.error === info.job?.error) return prev;
    return {key:weatherKey,info};
  }), [weatherKey]);
  const weatherData = useMemo(() => fog.data && {...fog.data,
    explorer:weatherPlan?.key === weatherKey ? weatherPlan.info : null}, [fog.data,weatherKey,weatherPlan]);
  const [weatherSlot,setWeatherSlot] = useState(0);
  const fogClick = useRef(null);
  const savedFogProbes = useMemo(() => fogProbes(notes.saved), [notes.saved]);
  const weatherPair = useSitePair(analysisNote,savedFogProbes);
  const fogPair = useSitePair(analysisNote,savedFogProbes,fog.settings.source==="cerra");
  const {points:weatherPoints,setPoints:setWeatherSites} = weatherPair;
  const {points:fogPoints,setPoints:setFogPoints} = fogPair;
  const [fogSlot, setFogSlot] = useState(0);
  const localLayers = useMemo(() => withAtmosphere(withFog(liveRainLayers(manifest, climate), fog.data, fog.settings),
    weatherData, weatherSettings), [manifest, climate, fog.data, fog.settings, weatherData, weatherSettings]);
  const layers = useUpdatedLayers(localLayers,snapshot);
  const activeGroups = useMemo(() => climate || snapshot || manifest.fog ? layerGroups({ ...manifest, layers }, archiveId) : groups,
    [manifest, layers, archiveId, groups, climate, snapshot]);
  useEffect(() => { if (climate) storePreferences(climate, rainSetting); }, [climate]);
  const imported = preferredLayers?.find(id => layers.some(item => item.id === id));
  const preferred = imported || layers.find(l => l.id === session.layerId && l.frames?.length)?.id || manifest.defaultLayer;
  const jumpDate = useRef(imported ? null : session.date);
  const resume = ecology && preferred === session.layerId && !imported;
  const lastCamera = useRef(session.camera);
  const savedState = useRef({});
  const references = useMemo(() => {
    const local = manifest.layers.filter((layer) => layer.group === "Reference maps" && layer.frames.length)
      .sort((a, b) => Number(b.id === manifest.base) - Number(a.id === manifest.base));
    // Keep cartographic detail and labels above the photography.
    return terrainAvailable ? [imageryReference, ...local] : local;
  }, [manifest, terrainAvailable]);
  const [layerId, setLayerId] = useState(() => {
    const data = layers.filter((item) => item.group !== "Reference maps" && item.id !== "eco-hatch" && item.frames?.length);
    return data.find((item) => item.id === preferred)?.id ?? data[0]?.id;
  });
  const [rasterSettings, setRasterSettings] = useState(() => {
    const initiallyVisible = references.find((item) => item.id === preferred)?.id ?? (layerId ? null : manifest.base);
    return Object.fromEntries(references.map(({ id }) => {
      const previous = ecology && id === "mtn25" ? session.rasters?.topography : null;
      return [id, session.rasters?.[id] ?? previous ??
        { enabled: id === initiallyVisible, opacity: layerId && id !== imageryReference.id ? 35 : 100 }];
    }));
  });
  const imagery = rasterSettings[imageryReference.id];
  const imageryEnabled = Boolean(imagery?.enabled && imagery.opacity > 0);
  const [imageryFailed, setImageryFailed] = useState(false);
  const onImageryError = useCallback(() => {
    setImageryFailed(true);
    setRasterSettings(current => ({ ...current, [imageryReference.id]: { ...current[imageryReference.id], enabled: false } }));
  }, []);
  const overlay = terrainAvailable ? terrain.osmPreferences.settings : null;
  const referenceSettings = overlay ? { ...rasterSettings, osm: overlay } : rasterSettings;
  const [cadenceChoice, setCadenceChoice] = useState(resume ? session.cadence ?? null : null);
  const [monthlyView, setMonthlyView] = useState(resume ? session.monthlyView || "ndvi" : "ndvi");
  const [filter, setFilter] = useState(resume ? session.filter || "all" : "all");
  const [monthDay, setMonthDay] = useState(resume ? session.monthDay || "05-01" : "05-01");
  const [range, setRange] = useState(resume && Array.isArray(session.range?.years) ? session.range : allYears);
  const [compare, setCompare] = useState(false);
  const [opacity, setOpacity] = useState(session.opacity ?? 96);
  const [showDataAge, setShowDataAge] = useState(false);
  const [fps, setFps] = useState(4);
  const [loop, setLoop] = useState(true);
  const [skipSparseLandsat, setSkipSparseLandsat] = useState(true);
  const [mainMap, setMainMap] = useState(null);
  const [leftMap, setLeftMap] = useState(null);
  const [still, setStill] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [cacheProgress, setCacheProgress] = useState(null);
  const [presented, setPresented] = useState(null);
  const [wanted, setWanted] = useState(null);
  const [pinned, setPinned] = useState(null);
  const [pinnedVisible, setPinnedVisible] = useState(null);
  const [sitePhoto, setSitePhoto] = useState(null);
  const fire = useWildfires(manifest.wildfires, range.exact ? null : range.years, session.fires, manifest.regional?.ids,
    panel === "fires", () => setPanel("fires"));
  const eventId = fire.open && fire.selected && fire.inSelection ? fire.selected.id : studyId;
  useEffect(() => {
    if (fire.open && fire.selected && fire.inSelection && fire.selected.id !== studyId) {
      setStudyId(fire.selected.id);
      setSelection("fire:" + fire.selected.id);
    } else if (fire.allFeatures.length && !fire.features.some(item => item.id === studyId)) {
      const id = fire.features.find(item => manifest.eco?.fires?.[item.id]?.pilot)?.id || fire.features[0]?.id || "";
      setStudyId(id);
      if (selection.startsWith("fire:")) setSelection(id ? "fire:" + id : "region");
    }
  }, [fire.open, fire.selected, fire.inSelection, fire.features, fire.allFeatures, studyId, manifest, selection]);
  const analysisLayers = useMemo(() => layers.map(item => scopedLayer(item, eventId))
    .filter(item => item.id !== "eco-hatch" && item.frames?.length && item.group !== "Reference maps"), [layers, eventId]);
  const studyGroups = useMemo(() => activeGroups.map(([name, layers]) => [name,
    layers.map(item => scopedLayer(item, eventId)).filter(item => !["eco-controls", "eco-recovery"].includes(item.id) || item.frames?.length)
  ]), [activeGroups, eventId]);
  const [fireMode, setFireMode] = useState(null);
  const [displayedFireFrame, setDisplayedFireFrame] = useState(null);
  const fireOption = fire.comparison?.options[fire.optionIndex];
  const fireFrames = fireMode ? fireOption?.frames : null;
  const fireFrame = fireMode === "pair" ? fireFrames?.after : fireFrames?.change;
  const comparisonLayer = analysisLayers.find(item => item.id === compareLayerId);
  const split = !still && (fireFrames ? fireMode === "pair" : terrainCompare || compare || !!comparisonLayer);
  const results = useResults(ecology,panel,mainMap,split);
  const swipe = panel === "results" && !split && !still && results.any && results.look === "swipe";
  const soloResults = panel === "results" && results.any && results.look === "solo" && !still;
  useSlopeOverlay(mainMap, surface.surface, filters[1], maskStyle);
  useSlopeOverlay(leftMap, surface.surface, swipe ? filters[1] : filters[0], maskStyle);
  const fireInteraction = useRef(null);
  const restorationClick = useRef(null);
  const terrainClick = useRef(null);
  const firePresentation = useRef(null);
  const noteClick = useRef(notes.click);
  noteClick.current = notes.click;
  const lastPresentation = useRef(0);
  const maps = useRef({ main: null, left: null });
  const playbackPosition = useRef(null);
  const [terrainError, setTerrainError] = useState("");
  const dem = terrainError ? null : terrain.status?.dem;
  const osm = terrain.status?.osm;
  const in3D = Boolean(terrainAvailable && terrain.settings.enabled && dem);
  const localGrid = localReading?.survey;
  const terrainGrids = useMemo(() => terrainSurveys(results.runs || [], localGrid), [results.runs, localGrid]);
  const surveyRevision = terrainGrids.map(grid => grid.key).join(".");
  const [lidarIssue, setLidarIssue] = useState(null);
  const warnLidar = useCallback((message, fatal = false) => {
    setLidarIssue(previous => previous?.fatal ? previous : { message, fatal });
  }, []);
  useEffect(() => setLidarIssue(null), [surveyRevision, terrain.settings.ground, in3D]);
  const enhanced = Boolean(in3D && terrain.settings.ground === "enhanced" && terrainGrids.length && !lidarIssue?.fatal);
  const showTerrainCredit = !still && terrainAvailable && dem && (in3D || terrain.settings.shading2D || showContext);
  const lensProps = {
    focalLength: terrain.settings.focalLength,
    onLensChange: focalLength => terrain.change({ focalLength }),
  };
  useEffect(() => { setTerrainError(""); }, [terrain.status?.dem?.revision]);
  const reduced = in3D && playing && terrain.settings.quality === "smooth" && fps >= 5;

  const layer = analysisLayers.find((item) => item.id === layerId) ?? manifest.layers.find((item) => item.id === layerId && !item.id.startsWith("eco-"));
  const dynamic = layer?.kind === "satellite" || layer?.kind === "weather";
  const playable = dynamic || layer?.kind === "event";
  const satelliteGaps = layer && hasSatelliteGaps(layer, manifest);
  const cadence = cadenceChoice ?? (layer?.ndviSeries ? "regular" : satelliteGaps || layer?.gapFill || layer?.hasSupplementalCaptures ? "captures" : "slots");
  const seasonalComparison = cadence === "same-season";
  const dateSeries = useMemo(() => {
    if (layer?.fog || layer?.atmosphere) return layer.frames.map(frame => ({date:frame.captured, label:frame.label, frame, status:"modelled"}));
    const interval = range.exact ? { from: range.from, through: range.through } : { years: range.years };
    return layer ? timeline(layer, manifest, { cadence, filter, monthDay, ...interval }) : [];
  }, [layer, manifest, cadence, filter, monthDay, range]);
  const ticks = useMemo(() => timelineTicks(dateSeries), [dateSeries]);
  const monthly = layer?.ndviSeries?.cadence === "monthly";
  const displayedFrame = useMemo(() => (frame) => {
    const variant = monthly && frame?.monthlyViews?.[monthlyView];
    return variant ? { ...frame, ...variant } : frame;
  }, [monthly, monthlyView]);
  const series = useMemo(() => monthly && monthlyView !== "ndvi"
    ? dateSeries.map((item) => ({ ...item, frame: displayedFrame(item.frame) })) : dateSeries,
    [dateSeries, displayedFrame, monthly, monthlyView]);
  const observed = useMemo(() => series.filter((entry) => entry.frame && entry.status !== "reused"), [series]);
  const skipSparseMonths = skipSparseLandsat && Boolean(layer?.mixedCadence);
  const skippedMonths = useMemo(() => skipSparseMonths
    ? series.filter(({ frame }) => isSparseLandsatFrame(frame)).length : 0, [series, skipSparseMonths]);
  const dateChoices = useMemo(() => {
    if (layer?.weatherDays) return series.flatMap(e=>e.frame ? [e.frame] : []);
    const visible = seasonalComparison ? series.map((entry) => entry.frame) : (layer?.frames ?? []).map(displayedFrame);
    if (layer?.fog || layer?.atmosphere) return visible;
    const choices = new Map(visible.map((frame) => [frame.captured + "_" + (frame.interval || ""), frame]));
    return [...choices.values()].sort((a, b) => a.captured.localeCompare(b.captured));
  }, [layer, seasonalComparison, series, displayedFrame]);
  const position = still && wanted !== null ? wanted : presented?.series === series ? presented.index : -1;
  const entry = series[position];
  const syncWeather = comparisonLayer?.kind === "weather" && layer?.kind === "weather";
  const leftChoices = useMemo(() => comparisonLayer?.weatherDays || syncWeather
    ? timeline(comparisonLayer, manifest, syncWeather ? {cadence,filter} : {cadence:"daily"})
      .flatMap(e=>e.frame ? [e.frame] : [])
    : comparisonLayer?.frames ?? dateChoices,[comparisonLayer,manifest,dateChoices,syncWeather,cadence,filter]);
  const weatherMatches = useMemo(() => syncWeather
    ? new Map(leftChoices.map(f => [f.captured, f])) : null,[syncWeather,leftChoices]);
  const referenceFrame = useMemo(() => {
    if (fireFrames) return fireFrames.before;
    const manual = pinned && leftChoices.find(item => frameChoice(item) === pinned);
    if (manual) return manual;
    if (weatherMatches) {
      const match = weatherMatches.get(entry?.date);
      return entry?.frame && match && (match.days || 1) === (entry.frame.days || 1) ? match : null;
    }
    if (comparisonLayer?.fog && layer?.fog && entry?.frame) return leftChoices[position] || leftChoices[0];
    if ((comparisonLayer?.atmosphere || layer?.atmosphere) && comparisonLayer && entry?.date) {
      return leftChoices.find(f => f.label === entry.frame?.label && f.captured === entry.date) ||
        leftChoices.find(f => f.captured === entry.date) || leftChoices[closestDate(leftChoices,entry.date)] || null;
    }
    if (comparisonLayer && entry?.date) {
      const match = comparisonLayer.kind === "event" && !comparisonLayer.id.startsWith("eco-rain") && leftChoices.find(f => f.captured?.slice(0, 4) === entry.date.slice(0, 4));
      return match || leftChoices[closestDate(leftChoices, entry.date)] || leftChoices[0];
    }
    return leftChoices[0];
  }, [fireFrames, leftChoices, pinned, comparisonLayer, entry, layer, position, weatherMatches]);
  const scrubberPosition = Math.max(0, wanted ?? position);
  const scrubberMax = Math.max(0, series.length - 1);
  const previous = nextPlayableIndex(series, position, -1);
  const following = nextPlayableIndex(series, position, 1);
  const first = nextPlayableIndex(series, -1, 1, skipSparseMonths);
  const nextPlayback = nextPlayableIndex(series, position, 1, skipSparseMonths);
  const canPlay = !still && first >= 0 && nextPlayableIndex(series, first, 1, skipSparseMonths) >= 0;
  // The flat viewport cache cannot cover the full ground footprint of a tilted map.
  // In 3D both speed modes stage georeferenced tiles through MapLibre.
  const fast = playing && !in3D && !layer?.fog && !layer?.atmosphere && fps > MAX_LIVE_FPS;
  playbackPosition.current = { position, wanted, fast };
  fireInteraction.current = { advance: fire.advance, select: selectFire, show: showPlaybackFires };

  const attach = useMemo(() => {
    function pane(name, setMap) {
      return (node) => {
        let map;
        try {
          map = new MapPlayer(node, archiveId, manifest, {
            camera: cameras.get(manifest.regional?.key || archiveId) ?? lastCamera.current,
            references,
            onMove(next) {
              cameras.set(manifest.regional?.key || archiveId, next);
              lastCamera.current = next;
              const other = maps.current[name === "main" ? "left" : "main"];
              other?.sync(next);
            },
            onViewportChange() {
              const { position, fast } = playbackPosition.current;
              if (name === "main" && (fast || map?.showingCache)) {
                setPlaying(false);
                if (position >= 0) setWanted(position);
              }
            },
            onPoint(coordinate, fireId, restorationId) {
              if (noteClick.current(coordinate)) return;
              if (name === "main" && terrainClick.current?.(coordinate)) return;
              if (onFreeze.current) return onFreeze.current(coordinate, name);
              if (fogClick.current && name === "main") return fogClick.current(coordinate);
              if (restorationId) return restorationClick.current?.(restorationId);
              if (fireId) fireInteraction.current.select(fireId);
            },
            onError: setError,
            onImageryError,
            onTerrainError: (message, was3D = true) => setTerrainError((was3D ? "Returned to 2D. " : "") + message),
          });
        } catch (reason) {
          if (/webgl|web gl/i.test(reason.message)) {
            setPlaying(false);
            setLoading(false);
            setStill(true);
            return;
          }
          setError(reason.message);
          return;
        }
        cameras.set(manifest.regional?.key || archiveId, map.camera());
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
  }, [archiveId, manifest, references, cameras, onImageryError]);

  const lastTimelineLayer = useRef(null);
  const forecastChoice = useRef("");
  useEffect(() => {
    setPlaying(false);
    setPresented(null);
    fire.clear();
    // Skip empty leading slots, but keep the first map even if playback skips sparse months.
    const firstMap = dateSeries.findIndex((item) => item.frame);
    const refreshed = layer?.dynamicsScope && lastTimelineLayer.current?.id === layer.id && lastTimelineLayer.current !== layer;
    const previousDate = refreshed && presented ? presented.series[presented.index]?.date : null;
    lastTimelineLayer.current = layer;
    const fogLabel = layer?.fog?.source === "forecast" && forecastChoice.current
      ? forecastChoice.current : (layer?.fog || layer?.atmosphere) && presented?.series[presented.index]?.frame?.fog
      ? presented.series[presented.index].label : null;
    forecastChoice.current = "";
    const requested = fogLabel ? dateSeries.findIndex(item => item.label === fogLabel)
      : closestDate(dateSeries, jumpDate.current || previousDate);
    jumpDate.current = null;
    setWanted(dateSeries.length ? Math.max(0, requested < 0 ? firstMap : requested) : null);
  }, [dateSeries]);

  useEffect(() => {
    mainMap?.setOpacity(soloResults ? 0 : opacity / 100);
    leftMap?.setOpacity(opacity / 100);
  }, [opacity, mainMap, leftMap, soloResults]);

  useEffect(() => {
    if (terrainError && terrain.settings.enabled) terrain.change({ enabled: false });
  }, [terrainError, terrain.settings.enabled]);

  useEffect(() => {
    for (const player of [mainMap, leftMap]) {
      if (terrainAvailable) player?.setTerrain({ settings: terrain.settings, dem, osm, overlay, showContext,
        reduced, imageryEnabled, surveys: enhanced ? terrainGrids : [], warn: warnLidar });
      else player?.setShowContext(showContext);
    }
  }, [showContext, mainMap, leftMap, terrainAvailable, terrain.settings, dem, osm, overlay, reduced, imageryEnabled,
    enhanced, terrainGrids, warnLidar]);

  const scoreVisible = !fireFrame && (layerId === "eco-score" || comparisonLayer?.id === "eco-score");
  const hatchFor = (id, frame) => hatch && scoreVisible && id === "eco-score" && frame &&
    hatchFrames?.find(item => item.captured === frame.captured);
  const activeHatch = hatchFor(layerId, entry?.frame);
  const referenceHatch = hatchFor(comparisonLayer?.id || layerId, terrainCompare ? entry?.frame : pinnedVisible);
  useEffect(() => {
    mainMap?.setReferenceOverlays(soloResults ? {} : rasterSettings, !soloResults && activeHatch);
    leftMap?.setReferenceOverlays(rasterSettings, swipe ? activeHatch : referenceHatch);
  }, [rasterSettings, mainMap, leftMap, activeHatch, referenceHatch, swipe, soloResults]);

  useEffect(() => {
    mainMap?.setSitePhoto(soloResults ? null : sitePhoto);
    leftMap?.setSitePhoto(sitePhoto);
  }, [sitePhoto, mainMap, leftMap, soloResults]);

  const drawingNote = notes.drawing;
  const drawingRegion = drawingNote && notes.draft.kind === "roi";
  const mapNotes = useMemo(() => manifest.regional ? selectedNotes(notes.overlay, manifest.boundary) : notes.overlay,
    [notes.overlay, manifest]);
  const regions = useMemo(() => mapNotes.features.filter(note =>
    note.geometry.type === "Polygon" || note.geometry.type === "MultiPolygon"), [mapNotes]);
  const probes = useMemo(() => mapNotes.features.filter(note => note.geometry.type === "Point" &&
    !note.properties.draft && (note.properties.showSymbol !== false || note.properties.showValue !== false)), [mapNotes]);
  useEffect(() => {
    mainMap?.setNotes(mapNotes, drawingNote);
    leftMap?.setNotes(mapNotes, drawingNote);
  }, [mapNotes, drawingNote, mainMap, leftMap]);
  useEffect(() => {
    if (notes.ready && selection.startsWith("note:") && !notes.saved.some(note => "note:" + note.id === selection)) {
      setSelection("region");
    }
  }, [notes.ready, notes.saved, selection]);

  useEffect(() => {
    mainMap?.setWildfireData(fire.features);
    leftMap?.setWildfireData(fire.features);
  }, [fire.features, mainMap, leftMap]);

  const studyingFire = (panel && panel !== "fires" && selection === "fire:" + eventId) || layer?.frames?.[0]?.fireId === eventId;
  const selectedFire = fire.open ? fire.selected?.id : studyingFire ? eventId : null;
  const fireDay = playableDay(entry, layer, manifest);
  const referenceFireDay = terrainCompare ? fireDay : pinnedVisible?.periodEnd ?? pinnedVisible?.captured;
  const restorationDay = fireFrames ? displayedFireFrame?.periodEnd ?? displayedFireFrame?.captured :
    entry?.frame?.periodEnd ?? fireDay;
  const gador = useGador({
    boundary: ecology ? manifest.boundary : null, initial: session.gador, mainMap, leftMap,
    day: restorationDay, referenceDay: terrainCompare || swipe ? restorationDay : referenceFireDay,
  });
  restorationClick.current = gador.pick;
  const restorationNote = gador.active && !gador.settings.follow && gador.shown > 0 &&
    <div className="gador-all-dates">Gádor overlays · all dates</div>;
  const imageryNote = imageryEnabled &&
    <span className="map-date-label">Online imagery · mixed dates, fixed during playback</span>;
  const showOsmCredit = !still && ((terrainAvailable && ((showContext && (dem || osm?.municipal)) || (overlay.enabled && osm?.studyOverlay))) ||
    (ecology && gador.settings.restoration));
  function showPlaybackFires(item) {
    if (!mainMap || !fire.available) return;
    firePresentation.current = { series, item };
    const activeIds = new Set();
    if (fire.enabled && playable && !fireFrames && !item?.frame?.composite) {
      for (const { id } of firesInWindow(fire.features, item)) activeIds.add(id);
      for (const { feature } of fire.notices) activeIds.add(feature.id);
    }
    mainMap.setWildfireDate(playableDay(item, layer, manifest), {
      enabled: fire.enabled, selectedId: selectedFire, activeIds, markers: fire.markers, comparison: !!fireFrames,
      labels: fire.labels, hold: fire.hold,
    });
  }

  // A fast loop may already be painting January when React finishes the December
  // update. Refresh controls and expiring notices against the map being painted.
  useEffect(() => {
    const painted = firePresentation.current;
    showPlaybackFires(painted?.series === series ? painted.item : undefined);
  }, [mainMap, series, fireFrames, fire.features, fire.enabled, fire.markers, fire.notices, selectedFire, fire.labels.positions]);

  useEffect(() => {
    leftMap?.setWildfireDate(swipe ? fireDay : referenceFireDay, {
      enabled: fire.enabled, selectedId: selectedFire, comparison: !!fireFrames,
    });
  }, [fire.features, fire.enabled, referenceFireDay, selectedFire, fireFrames, leftMap, swipe, fireDay]);

  useEffect(() => {
    setPinned(null);
    setPinnedVisible(null);
  }, [layerId, compareLayerId, eventId]);

  useEffect(() => {
    if (!leftMap || !split || terrainCompare) return;
    const controller = new AbortController();
    leftMap.stage(referenceFrame, controller.signal, { showDataAge }).then(async (commit) => {
      controller.signal.throwIfAborted();
      await commit();
      controller.signal.throwIfAborted();
      setPinnedVisible(referenceFrame);
    }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [leftMap, split, referenceFrame, showDataAge, terrainCompare]);

  useEffect(() => {
    if (!mainMap || !fireFrame) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    mainMap.stage(fireFrame, signal).then(async (commit) => {
      signal.throwIfAborted();
      await commit();
      signal.throwIfAborted();
      setDisplayedFireFrame(fireFrame);
      setError("");
    }).catch((reason) => { if (!signal.aborted) setError(reason.message); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [mainMap, fireFrame]);

  useEffect(() => {
    if (!mainMap || !fast || first < 0) return;
    const controller = new AbortController();
    const { signal } = controller;
    const current = playbackPosition.current;
    const after = current.wanted === null ? current.position : current.wanted - 1;
    const following = nextPlayableIndex(series, after, 1, skipSparseMonths);
    const start = following >= 0 ? following : first;
    setLoading(false);

    async function play() {
      const frames = series.filter((item) => isPlayableEntry(item, skipSparseMonths)).map((item) => item.frame);
      const cache = await mainMap.cachePlayback(frames, signal, (done, total) => setCacheProgress({ done, total }), showDataAge);
      signal.throwIfAborted();
      setCacheProgress(null);
      await playCachedTimeline(cache, series, start, { fps, loop, signal, skipSparseMonths,
        present: async (index, bitmap, render) => {
          // Change fire visibility before painting the next raster, including the first frame of a loop.
          fireInteraction.current.show(series[index]);
          if (render) await Promise.all([
            mainMap.showCached(cache, bitmap, signal),
            terrainCompare && leftMap?.showCached(cache, bitmap, signal),
          ]);
          signal.throwIfAborted();
          lastPresentation.current = performance.now();
          fireInteraction.current.advance(series[index], true);
          setPresented({ series, index });
          setWanted(null);
          setError("");
        },
      });
      if (!signal.aborted) setPlaying(false);
    }

    play().catch((reason) => {
      if (!signal.aborted) {
        setPlaying(false);
        setCacheProgress(null);
        setError(reason.message);
      }
    });
    return () => {
      controller.abort();
      mainMap.pauseCachedPlayback();
      if (terrainCompare) leftMap?.pauseCachedPlayback();
      setCacheProgress(null);
    };
  }, [mainMap, fast, first, series, fps, loop, showDataAge, skipSparseMonths, terrainCompare, leftMap]);

  useEffect(() => {
    if (!mainMap || fast || fireFrame) return;
    if (series.length === 0) {
      const controller = new AbortController();
      for (const player of terrainCompare ? [mainMap, leftMap] : [mainMap]) {
        player?.stage(null, controller.signal).then((clear) => {
          if (!controller.signal.aborted) return clear();
        }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
      }
      setLoading(false);
      return () => controller.abort();
    }
    let next = wanted;
    if (terrainCompare && !leftMap) return;
    if (playing) {
      next = wanted === null ? nextPlayback : nextPlayableIndex(series, wanted - 1, 1, skipSparseMonths);
      if (next === -1) {
        if (!loop) {
          setPlaying(false);
          return;
        }
        next = first;
      }
    }
    // Replace a reduced frame (or the final flat cached image) at full resolution
    // when paused, including when a non-looping timeline ends.
    if (!playing && next === null && position >= 0 && (mainMap.current?.reduced ||
        (in3D && mainMap.showingCache))) next = position;
    if (next === null || !series[next]) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(false);
    const duration = 1000 / fps;
    const now = performance.now();
    const target = wanted === null && playing ? (lastPresentation.current || now) + duration : now;
    const delay = Math.max(0, target - now);
    const buffering = setTimeout(() => setLoading(true), delay + (playing ? 400 : 200));
    const buffered = upcomingFrames(series, next, loop, playing ? 3 : 2, playing && skipSparseMonths);
    Promise.all([
      mainMap.stage(series[next].frame, signal, { upcoming: buffered, showDataAge, reduced }),
      terrainCompare && leftMap.stage(series[next].frame, signal, { upcoming: buffered, showDataAge, reduced }),
      delay ? wait(delay, signal) : Promise.resolve(),
    ]).then(async ([commit, reference]) => {
      signal.throwIfAborted();
      fireInteraction.current.show(series[next]);
      await Promise.all([commit(), reference && reference()]);
      signal.throwIfAborted();
      // Budget tile composition and GPU presentation inside the frame interval.
      // A slow frame delays the sequence. Never fast-forward past an observation.
      lastPresentation.current = in3D ? Math.max(target, performance.now() - duration) : performance.now();
      fireInteraction.current.advance(series[next], playing);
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
  }, [series, first, nextPlayback, wanted, playing, mainMap, fps, loop, fast, showDataAge, fireFrame, skipSparseMonths, in3D, reduced, leftMap, terrainCompare]);

  function changeFireMode(mode) {
    setPlaying(false);
    fire.clear();
    setError("");
    setDisplayedFireFrame(null);
    if (mode) setTerrainCompare(false);
    setFireMode(mode);
    if (!mode && position >= 0) setWanted(position);
  }

  function selectFire(id) {
    if (fire.open && id === fire.selected?.id) return;
    if (fire.features.some(item => item.id === id)) setSelection("fire:" + id);
    if (fireMode) changeFireMode(null);
    // Browsing a later event can advance to its map, never override the date filter.
    const event = fire.allFeatures.find((feature) => feature.id === id)?.properties;
    const start = event?.start || event?.visibleFrom;
    if (playable && start && start > fireDay) {
      const index = series.findIndex((item) => item.frame && wildfireDay(item) >= start);
      if (index >= 0) seek(index);
    }
    fire.select(id);
  }

  function chooseLayer(id, targetDate) {
    if (panel === "fog" && !id.startsWith("fog-")) setPanel("");
    if (panel === "atmosphere" && !id.startsWith("cerra-")) setPanel("");
    const calculation = calculationFor(id);
    if (panel === "model" && calculation) setEditorId(calculation.id);
    if (fireMode) changeFireMode(null);
    if (id === compareLayerId) setCompareLayerId(layerId);
    if (targetDate && id === layerId && !fireMode) {
      const index = closestDate(series, targetDate);
      if (index >= 0 && (series[index].date?.slice(0, 7) === targetDate.slice(0, 7)
        || (range === allYears && filter === "all" && !cadenceChoice))) return seek(index);
    }
    jumpDate.current = targetDate || (id.startsWith("eco-") && entry?.date
      ? entry.date.slice(0, 4) + (id.startsWith("eco-rain") ? entry.date.slice(4) : "-12-31") : null);
    setPlaying(false);
    setRange(allYears);
    setFilter("all");
    setCadenceChoice(null);
    setMonthlyView("ndvi");
    setLayerId(id);
  }

  function updateReference(id, change) {
    if (id === "osm") return terrain.osmPreferences.change(change);
    if (id === imageryReference.id && change.enabled) setImageryFailed(false);
    setRasterSettings((current) => ({ ...current, [id]: { ...current[id], ...change } }));
  }

  function seek(index) {
    setPlaying(false);
    fire.clear();
    setWanted(Math.max(0, Math.min(series.length - 1, index)));
  }

  useEffect(() => { if (previewOpen) setPlaying(false); }, [previewOpen]);

  function togglePlay() {
    if (!canPlay || fireFrame) return;
    lastPresentation.current = 0;
    if (playing) {
      setPlaying(false);
    } else {
      if (wanted === null && nextPlayback === -1) setWanted(first);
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

  const showPanel = React.useCallback((id, modelId) => {
    if (id !== "fires" && fireMode) changeFireMode(null);
    if (modelId) setEditorId(modelId);
    setPlaying(false);
    if (id === "overview") setSelection(previous => previous || "region");
    setPanel(id);
  }, [fireMode, fireMode && position]);

  const profileReady = canProfile(layer?.fog);
  const weatherReady = !!layer?.atmosphere?.status.ready;
  useEffect(() => {
    if (panel === "fog" && !profileReady) setPanel("");
    if (panel === "atmosphere" && !weatherReady) setPanel("");
  }, [panel, profileReady, weatherReady, !!layer?.fog]);
  fogClick.current = profileReady && !fireFrames && !inspect && (!panel || panel === "fog") ? ({lng:lon,lat}) => {
    setFogPoints(points => points.map((point,i) => i === fogSlot
      ? {name:lat.toFixed(3) + "°, " + lon.toFixed(3) + "°", lon,lat} : point));
    showPanel("fog");
  } : null;
  const fogProfile = profileReady && {
    view:layer.fog.view, frame:entry?.frame, frames:series, seek,
    regions:fogRegions, region:fog.settings.region, source:fog.settings.source, revision:layer.fog.status.revision,
    ...fogPair, activeSlot:fogSlot, setActiveSlot:setFogSlot,
    mechanism:layer.fog.type, first:layer.fog.view.first, last:layer.fog.view.last, partial:layer.fog.status.partial,
    probes:savedFogProbes,
  };
  if (weatherReady && !fireFrames && !inspect && (!panel || panel === "atmosphere")) {
    fogClick.current = ({lng:lon,lat}) => {
      setWeatherSites(points => points.map((point,i) => i === weatherSlot
        ? {name:lat.toFixed(3) + "°, " + lon.toFixed(3) + "°", lon,lat} : point));
      showPanel("atmosphere");
    };
  }
  const weatherFrame = weatherReady && (entry?.frame || series[wanted ?? 0]?.frame || layer.frames[0]);
  const atmosphereProfile = weatherFrame && {
    layer, asset:weatherFrame.asset, frameLabel:weatherFrame.label, frameDate:weatherFrame.captured,
    region:layer.atmosphere.settings.region, regions:fogRegions, municipalities:manifest.regional?.municipalities ?? [],
    ...weatherPair, activeSlot:weatherSlot, setActiveSlot:setWeatherSlot,
    probes:savedFogProbes,
  };

  function regionalPreparation(id, regionalJob) {
    if (regionalJob?.startsWith("base-")) {
      setPreparation({product:regionalJob.slice(5)});
      showPanel("mainland");
      return;
    }
    setPreparation({ fire: id, regionalJob });
    showPanel("regional");
  }
  const regionalTerrain = ecology && manifest.regional
    ? { ...terrain, prepareRegional: job => regionalPreparation(null, job) } : terrain;

  function applyTerrain(filter, display, paired) {
    setTerrainFilter(filter);
    setMaskStyle(display);
    setTerrainCompare(paired);
    if (paired) {
      setCompare(false);
      setCompareLayerId("");
      if (!selection) setSelection("region");
      showPanel("overview");
    }
    if (paired !== terrainCompare) {
      setPlaying(false);
      if (position >= 0) setWanted(position);
    }
  }

  function beginNote(kind, note, location) {
    setPlaying(false);
    setInspect(false);
    notes.begin(kind, note, location);
    // The edit bar replaces the timeline and can change the map height.
    if (kind === "roi" && note) requestAnimationFrame(() => mainMap?.revealRegion(note));
  }

  const analyzeNote = React.useCallback(note => {
    notes.select(note.id);
    setSelection("note:" + note.id);
    setMetricRequest(null);
    showPanel("fields");
  }, [showPanel,notes.select]);

  const analyzeProbes = ecology && !inspect;
  const openProbe = React.useCallback((note, pane) => {
    if (analyzeProbes) return analyzeNote(note);
    const [lng,lat] = note.geometry.coordinates;
    if (onFreeze.current) onFreeze.current({lng,lat},pane);
    else setInspect({lng,lat,pane,frozen:true});
  }, [analyzeProbes, analyzeNote]);

  function prepare(job, weights, requireAll = false) {
    if (!weights) setEditorId(null);
    setPreparation({ jobs: job ? [job] : ["dynamics", "rain", "structure", "trees"], weights, requireAll });
    showPanel("prepare");
  }

  function selectEvent(id, metric = "Greenness") {
    if (!id) { setSelection("region"); showPanel(""); return; }
    setMetricRequest({ metric, fireId:id });
    setStudyId(id);
    setSelection("fire:" + id);
    fire.toggle(true);
    const day = manifest.eco?.fires?.[id]?.start || fire.features.find(f => f.id === id)?.properties.start;
    if (analysisLayers.some(l => l.id === monthlyId && l.frames.some(f =>
      !l.outside || f.captured.slice(0,7) === day?.slice(0,7)))) chooseLayer(monthlyId, day);
    else if (analysisLayers.some(l => l.id === "eco-rain")) chooseLayer("eco-rain", day);
    else if (!analysisLayers.find(l => l.id === layerId)?.frames.some(f => f.fireId === id)) chooseLayer(manifest.defaultLayer);
    showPanel("overview");
  }


  savedState.current = { regionKey: manifest.regional?.key, layerId, eventId, selection, range, filter, cadence: cadenceChoice, monthlyView,
    fires: fire.enabled, gador: gador.settings, rasters: rasterSettings, opacity, monthDay, showContext, hatch,
    date: entry?.date ?? savedState.current.date ?? session.date };
  useEffect(() => {
    if (!ecology) return;
    let timer;
    function save() {
      storePreferences({ ...savedState.current, camera: lastCamera.current });
    }
    function later() { clearTimeout(timer); timer = setTimeout(save, 250); }
    mainMap?.map.on("moveend", later);
    window.addEventListener("pagehide", save);
    return () => {
      clearTimeout(timer);
      mainMap?.map.off("moveend", later);
      window.removeEventListener("pagehide", save);
      save();
    };
  }, [mainMap, ecology]);
  useEffect(() => {
    if (!ecology || playing) return;
    const timer = setTimeout(() => storePreferences({ ...savedState.current, camera: lastCamera.current }), 250);
    return () => clearTimeout(timer);
  }, [ecology, playing, layerId, eventId, selection, entry, range, filter, cadenceChoice, monthlyView,
    fire.enabled, gador.settings, rasterSettings, opacity, monthDay, showContext, hatch]);

  const visibleFireFrame = still ? fireFrame : displayedFireFrame === fireFrame ? displayedFireFrame : null;
  const visibleReferenceFireFrame = pinnedVisible === referenceFrame ? pinnedVisible : null;
  // Sample the frame presented in each pane, never the one still loading.
  const live = showReadings(playing, fps);
  const mainSource = {frame:fireFrames ? visibleFireFrame : entry?.frame, layer:fireFrames ? null : layer,
    mode:fireFrames ? "ndvi" : monthlyView};
  // Keep the full-width reference in sync with the presented frame. Existing
  // date, slope and layer comparisons retain exclusive use of the second map.
  useEffect(() => {
    if (!swipe || !leftMap || !mainSource.frame) return;
    const c = new AbortController();
    leftMap.stage(mainSource.frame,c.signal,{showDataAge}).then(commit => {
      if (!c.signal.aborted) return commit();
    }).catch(e => { if (!c.signal.aborted) setError(e.message); });
    return () => c.abort();
  },[leftMap,swipe,mainSource.frame,showDataAge]);
  function showResult(row, patch) {
    results.setOpening({key:row.key,patch});
    showPanel("results");
  }
  const resultReference = sitePhoto ? "site-aerial" : references.filter(({id}) =>
    rasterSettings[id]?.enabled && rasterSettings[id].opacity > 0).at(-1)?.id || layerId;
  const backgrounds = [
    ...analysisLayers.filter(l => l.id===layerId ||
      ["al20-pnoa-current","al20-ams-series-b","hillshade","relief"].includes(l.id)),
    ...references,
    ...(sitePhoto ? [{id:"site-aerial", title:"Fixed site photograph"}] : []),
  ];
  function chooseResultReference(id) {
    if (id === "site-aerial") return;
    setSitePhoto(null);
    if (results.look === "solo") results.setLook("blend");
    // The chooser uses the same switches as the library. Keep vector labels,
    // hidden references' opacity settings and the selected camera intact.
    setRasterSettings(prev => Object.fromEntries(Object.entries(prev).map(([key,row]) =>
      [key,{enabled:key===id, opacity:key===id ? 100 : row.opacity}])));
    if (id === imageryReference.id) setImageryFailed(false);
    if (!references.some(r => r.id === id)) {
      if (!opacity) setOpacity(100);
      if (layerId !== id) chooseLayer(id);
    }
  }
  function openStudy(kind, row, preset={}) {
    results.setLaunch({row, mode:results.state[kind].mode, settings:row && results.state[kind], ...preset});
    if (kind === "fog") setLocalSetup(!row);
    showPanel(kind === "terrain" ? "lidar" : "fogLocal");
  }
  // Resolve the exact saved version through the local inventory. Never start
  // a calculation, silently choose a newer survey or override a manual choice.
  useEffect(() => {
    if (!terrainLink) return;
    if (panel) { setTerrainLink(null); return; }
    if (!mainMap || (results.loading && !results.errors.index)) return;
    setTerrainLink(null);
    const row = results.groups.terrain.flatMap(group => group.runs).find(run => run.key === terrainLink);
    if (row) {
      openStudy("terrain", row, {mode:"relief", settings:{streams:true, walls:true}});
    } else {
      results.select("terrain");
      if (!results.errors.index) results.notify("survey","This terrain study is unavailable in this archive. Choose a saved region.");
      showPanel("results");
    }
  }, [terrainLink, mainMap, panel, results.loading, results.errors.index]);
  const leftSource = split && (terrainCompare ? mainSource : {
    frame:fireFrames ? visibleReferenceFireFrame : pinnedVisible, layer:fireFrames ? null : comparisonLayer || layer,
    mode:comparisonLayer || fireFrames ? "ndvi" : monthlyView});
  function renderRegions(player) {
    return player && regions.map(note => <RegionBadge key={note.id} player={player} note={note}
      analyze={ecology ? analyzeNote : null} editing={!!notes.draft || !!inspect}/>);
  }
  function renderProbes(player, pane, source, filter) {
    if (!player || !probes.length) return null;
    const local = pane === "main" && localReading;
    // Keep the entire overlay stable between frames during fast playback.
    return <SavedProbes player={player} probes={probes} batch={notes.probeBatch} archive={archiveId}
      source={local || (live ? source : null)} surface={surface.surface} filter={!local && (filtered || terrainCompare) ? filter : null}
      editing={!!notes.draft} action={local ? "Trace" : analyzeProbes ? "Analyze" : "Inspect"} pane={pane}
      open={local ? local.open : openProbe} />;
  }
  const rain = layer?.id.startsWith("eco-rain") && !fireFrames;
  const shown = rain && layer.kind === "static" ? entry?.frame?.label : layer && entryTitle(entry, layer);
  const onSlots = cadence === "slots" && filter === "all";
  const calendarLabel = layer?.ndviSeries
    ? (monthly ? "Monthly window" : entry?.frame?.interval === "month" ? "Monthly Landsat window" : "Three-day window")
    : onSlots ? "Playback date" : "Date";
  const timelineCount = layer?.ndviSeries
    ? timelineQuantity(series.length, seasonalComparison ? "year" : monthly ? "month" : "window")
    : layer?.kind === "satellite" && onSlots
    ? timelineQuantity(series.length, "slot") + " · " + timelineQuantity(observed.length, "capture")
    : timelineQuantity(series.length, layer?.kind === "satellite" ? "capture" : "date");
  const capturedYears = satelliteGaps ? new Set(layer.frames.map((frame) => frame.captured.slice(0, 4))).size : 0;
  const years = Number(manifest.end.slice(0, 4)) - Number(manifest.start.slice(0, 4)) + 1;
  const preview = manifest.boundaryPreview && <BoundaryReview preview={manifest.boundaryPreview} />;
  const legend = !fireFrames && <Legend archiveId={archiveId} layer={layer} entry={dateSeries[position]} showDataAge={showDataAge} monthlyView={monthlyView}
          historyOverlap={layer?.historyOverlap ?? (monthly ? manifest.wildfires?.historyOverlap : null)}
          references={[...references, ...(overlay && osm?.studyOverlay ? [osmReference] : [])]
            .filter((item) => referenceSettings[item.id].enabled)}
          go={() => mainMap?.bookmark(layer.position, 14)} />;

  return (
    <div className={"workspace" + (ecology ? " eco-workspace" : "") + (panel ? " has-analysis" : "")}>
        {ecology ? <FieldLibrary legend={legend} monthlyView={monthlyView} tool={panel} fireDay={fireDay} gador={gador} fireComparison={!!fireFrames}
          results={results} fieldRequest={fieldRequest} openStudy={openStudy} editingTerrain={!!localReading}
          analyze={metric => { setMetricRequest({ metric }); showPanel("overview"); }}
          preview={preview} groups={studyGroups} selected={layerId}
          regionalPreparation={regionalPreparation} dynamicsStatus={dynamicsStatus}
          compareFire={() => { fire.select(eventId); changeFireMode("pair"); }}
          activeFrame={entry?.frame} chooseLayer={chooseLayer} references={referenceSettings} updateReference={updateReference}
          terrain={regionalTerrain} manifest={manifest} archiveId={archiveId} symbols={<MapSymbols manifest={manifest} gador />}
          eventId={eventId} selectEvent={selectEvent} zoom={feature => mainMap?.locateFeature(feature)} fire={fire}
          wildfires={manifest.wildfires ? { controls: <WildfireToggle fire={fire} />, active: fire.enabled } : null}
          showPanel={showPanel} fogPrepare={fog.prepare} prepare={prepare} /> : <aside className="sidebar">
        {preview}
        <h2>Map layers</h2>
        <MapSymbols manifest={manifest} />
        <LayerList groups={groups} selected={layerId} activeFrame={entry?.frame} chooseLayer={chooseLayer}
          references={referenceSettings} updateReference={updateReference} terrain={terrain}
          manifest={manifest} archiveId={archiveId}
          wildfires={manifest.wildfires ? { controls: <WildfireToggle fire={fire} />, active: fire.enabled } : null} />
        {legend}
      </aside>}

      <main className="viewer">
        {still ? <div className="preview-notice" role="status">
          <span><b>Map preview</b> · WebGL is unavailable in this browser. Choose a layer and date to see its
            saved map. Playback, local overlays, map tools and 3D require WebGL.</span>
          <button onClick={() => { setWanted(Math.max(0, position)); setStill(false); }}>Retry interactive map</button>
        </div> : <MapToolbar bookmarks={manifest.bookmarks} fit={() => mainMap?.fit()}
          terrain={terrainAvailable && <TerrainToolbar {...regionalTerrain} error={terrainError || terrain.error}
            surveyCount={terrainGrids.length} lidarIssue={lidarIssue}
            change={options => {
              if (options.enabled) setTerrainError("");
              terrain.change(options);
            }} />}
          locate={(mark) => mainMap?.bookmark(mark.position, mark.zoom)}
          notesMenu={<MapNotesMenu notes={notes} begin={beginNote}
            photo={sitePhoto} changePhoto={ecology ? setSitePhoto : null}
            locatePhoto={bounds => mainMap?.locateBounds(bounds)}
            analyze={ecology ? analyzeNote : null}
            locate={(note) => mainMap?.locateFeature(note)} />}
          layerCompare={ecology && <button type="button" className="eco-compare" aria-pressed={!!comparisonLayer}
            disabled={analysisLayers.length < 2 || !!fireFrames} onClick={() => {
              setTerrainCompare(false);
              setCompare(false); setPlaying(false);
              setCompareLayerId(comparisonLayer ? "" : (analysisLayers.find(l => l.id === (layerId === monthlyId ? "eco-annual" : monthlyId))
                ?? analysisLayers.find(l => l.id !== layerId))?.id);
            }}><Icon name="compare" />Compare layers</button>}
          compare={compare} toggleCompare={() => { setTerrainCompare(false); setCompareLayerId(""); setCompare(!compare); }}
          compareDisabled={dateChoices.length < 2 || Boolean(fireFrames)} boundaryPreview={manifest.boundaryPreview}>
          {in3D && mainMap && <CameraPositions player={mainMap} {...lensProps} />}
          {manifest.contextMap && <label className="map-context">
            <input type="checkbox" checked={showContext} onChange={(event) => setShowContext(event.target.checked)} />
            Show surrounding map
          </label>}
          {monthly && !fireFrames && <select aria-label="Monthly NDVI view" title={monthlyView === "ndvi" ? termTitle("NDVI") : undefined}
            value={monthlyView} onChange={(event) => {
            if (position >= 0) seek(position);
            setMonthlyView(event.target.value);
          }}>
            {monthlyMapViews.map(([value, name]) => <option key={value} value={value} title={termTitle(name)}>{name}</option>)}
          </select>}
          {scoreVisible && hatchFrames?.length > 0 && <label className="map-context">
            <input type="checkbox" checked={hatch} onChange={event => setHatch(event.target.checked)} />
            Hatch low support (&lt;70%)
          </label>}
          {layer?.gapFill && <label className="map-context">
            <input type="checkbox" checked={showDataAge} onChange={(event) => {
              setShowDataAge(event.target.checked);
              if (position >= 0) seek(position);
            }} />
            Show observation age
          </label>}
          {layer && <label className="opacity">Opacity <input type="range" min="0" max="100" value={opacity} aria-label="Layer opacity" onChange={(event) => setOpacity(Number(event.target.value))} /></label>}
        </MapToolbar>}

        {layer?.atmosphere && !fireFrames && <AtmosphereTools layer={layer} settings={weatherSettings}
          change={next => { setPlaying(false); setWeatherSettings(next); }}
          regions={fogRegions} profile={()=>showPanel("atmosphere")} publish={publishWeather}/>}
        {layer?.fog && !fireFrames && <FogTools layer={layer} settings={fog.settings} chooseLayer={chooseLayer}
          publish={fog.publish} regions={fogRegions} seek={seek} position={position} locate={feature=>mainMap?.locateFeature(feature)}
          update={next => {
            setPlaying(false);
            if (panel==="fog" && (next.source!==fog.settings.source || next.region!==fog.settings.region)) setPanel("");
            if (next.source==="forecast" && fog.settings.source==="forecast" && next.region === fog.settings.region) {
              forecastChoice.current = series[wanted ?? position]?.label || forecastChoice.current;
            } else forecastChoice.current = "";
            fog.update(next);
          }} profile={()=>showPanel("fog")} local={()=>{setLocalSetup(true); showPanel("fogLocal");}} />}
        {rain && <RainSelector manifest={manifest} layers={layers} layerId={layerId} chooseLayer={chooseLayer}
          climate={climate} update={next => { setPlaying(false); setClimate(next); }} />}
        <div className={"maps" + (split ? " split" : "")}>
          {ecology && <ResultMaps player={mainMap} results={results} editing={panel==="lidar" && !!localReading}/>}
          {!still && <MapTools inspect={inspect} setInspect={setInspect} notes={notes} begin={beginNote}>
            {ecology && <button aria-label="Terrain filters" title="Terrain filters" ref={terrainAnchor}
              className="map-filter-toggle" aria-pressed={filtered || terrainCompare} aria-expanded={slopeMenu}
              onClick={() => setSlopeMenu(open => !open)}><ToolIcon name="slopes" />
              {terrainCompare ? "North / South" : filtered ? "Filtered" : "Filters"}</button>}
            {(filtered || terrainCompare) && <button aria-label="Reset terrain filters" title="Reset terrain filters"
              onClick={() => applyTerrain(allTerrain,"dim",false)}>×</button>}
          </MapTools>}
          {!still && slopeMenu && <SlopeMenu anchor={terrainAnchor} close={() => setSlopeMenu(false)}
            filter={terrainFilter} display={maskStyle} compare={terrainCompare} apply={applyTerrain}
            reset={() => applyTerrain(allTerrain,"dim",false)} grid={surface.surface} error={surface.error}
            retry={surface.retry} rainfall={rain} disabled={!!fireFrames} />}
          {renderRegions(mainMap)}
          {renderProbes(mainMap, "main", mainSource, filters[1])}
          {panel === "fog" && profileReady && <FogLocations player={mainMap} points={fogPoints}/>}
          {panel === "atmosphere" && weatherReady && <FogLocations player={mainMap}
            points={weatherPoints.map(p=>Number.isFinite(p?.lon) && Number.isFinite(p?.lat) ? p : null)}/>}
          {split && renderRegions(leftMap)}
          {split && renderProbes(leftMap, "left", leftSource, filters[0])}
          {!still && inspect && <PixelInspector players={{main:mainMap,left:leftMap}} archive={archiveId}
            main={mainSource} left={leftSource} live={live} initialPoint={typeof inspect === "object" ? inspect : null}
            surface={surface.surface} error={surface.error} onFreeze={onFreeze} playing={playing} filters={filters} compare={terrainCompare}
            onSave={location => beginNote("marker",null,location)} />}
          {split && (
            <section className="map-panel" aria-label="Reference date map">
              <MapPane ariaLabel="Reference map" attach={attach.left} />
              {terrainCompare && <div className="slope-badge north">North-facing · NW / N / NE</div>}
              <MapDatePanel className="reference" hidden={terrainCompare || Boolean(fireFrames && !visibleReferenceFireFrame)}>
                {fireFrames ? <WildfireMapLabel frame={visibleReferenceFireFrame} /> : <>
                  {comparisonLayer && <label>Reference layer
                    <select value={compareLayerId} aria-label="Reference layer" onChange={event => setCompareLayerId(event.target.value)}>
                      {analysisLayers.filter(l => l.id !== layerId).map(l => <option value={l.id} key={l.id}>{l.title}</option>)}
                    </select>
                  </label>}
                  {(comparisonLayer || layer)?.weatherDays ? <WeatherReference
                    key={[layerId,compareLayerId,cadence,filter].join("-")}
                    choices={leftChoices} reference={referenceFrame} automatic={!!comparisonLayer}
                    syncWeather={syncWeather} pinned={pinned} setPinned={setPinned}/> : <label>Reference date
                    <select value={comparisonLayer ? pinned ?? "" : (referenceFrame ? frameChoice(referenceFrame) : "")} aria-label="Reference date" onChange={(event) => setPinned(event.target.value || null)}>
                      {comparisonLayer && <option value="">Nearest available date</option>}
                      {leftChoices.map((frame) => <option value={frameChoice(frame)} key={frameChoice(frame)}>{referenceLabel(frame)}</option>)}
                    </select>
                  </label>}
                  {pinnedVisible && <div className="capture-note">Showing {referenceLabel(pinnedVisible)}</div>}
                </>}
                {imageryNote}
                {restorationNote}
              </MapDatePanel>
            </section>
          )}
          <section className="map-panel" aria-label="Playback map">
            {still ? <RasterPreview archive={archiveId} manifest={manifest} frame={mainSource.frame} showDataAge={showDataAge} />
              : <MapPane ariaLabel="Map" attach={attach.main} />}
            {swipe && <>
              <section className="res-swipe" aria-label="Reference beneath results"
                style={{clipPath:"inset(0 "+(100-swipePosition)+"% 0 0)"}}>
                <MapPane ariaLabel="Swipe reference" attach={attach.left}/>
              </section>
              <SwipeHandle position={swipePosition} change={setSwipePosition}/>
            </>}
            {still && imageryEnabled && <ImageryPreview manifest={manifest} opacity={imagery.opacity} onError={onImageryError} />}
            {!still && terrainCompare && <div className="slope-badge south">South-facing · SW / S / SE</div>}
            {in3D && mainMap && <Navigation player={mainMap} {...lensProps} />}
            {(imageryEnabled || showTerrainCredit || showOsmCredit || sitePhoto) && <div className="terrain-credit">
              {sitePhoto && !still && <>
                <a href={sitePhoto.frame.sourceUrl} target="_blank" rel="noreferrer">{sitePhoto.frame.credit}</a>
                {sitePhoto.frame.period === "1956" ? " · 1956–57" : " · Recent mosaic"}
                {" · Fixed photo " + sitePhoto.opacity + "%"}
                {(imageryEnabled || showTerrainCredit || showOsmCredit) && <br />}
              </>}
              {imageryEnabled && <>
                <a href={imageryReference.sourceUrl} target="_blank" rel="noreferrer">{imageryReference.source}</a>
                {" · "}<a href="https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN_eng.pdf"
                  target="_blank" rel="noreferrer">CC BY 4.0 scne.es</a>
                {(showTerrainCredit || showOsmCredit) && <br />}
              </>}
              {showTerrainCredit && terms("IGN / CNIG · MDT05")}
              {showTerrainCredit && enhanced && " + MDT50cm-cob3"}
              {showTerrainCredit && showOsmCredit && " · "}
              {showOsmCredit && <a href={osmReference.sourceUrl} target="_blank" rel="noreferrer">{osmReference.source}</a>}
            </div>}
            <MapDatePanel className={!fireFrames && entry?.status === "reused" ? "reused" : ""}
              hidden={fireFrames ? !visibleFireFrame : !layer}>
              {localReading ? <>
                <strong>{localReading.layer.title} · 0.5 m</strong>
                <div className="capture-note">IGN · MDT50cm-cob3 · CC BY 4.0 scne.es</div>
              </> : fireFrames ? <WildfireMapLabel frame={visibleFireFrame} mode={fireMode} /> : layer && <>
                {dynamic && entry?.date && <span className="map-date-label">{ecology ? hintTerms(layer.title) : calendarLabel}{entry.partial ? " · provisional" : ""}</span>}
                <strong data-testid="display-date">{terms(shown)}</strong>
                <div className="capture-note" data-testid="capture-note">{terms(layer.atmosphere
                  ? [layer.title, layer.atmosphere.settings.level > 0 &&
                      layer.atmosphere.settings.mode !== "terrain" && layer.atmosphere.settings.level+" m",
                    atmosphereReading(layer.atmosphere.settings), layer.unit, layer.atmosphere.status.partial &&
                      "Partial CERRA · " + layer.atmosphere.status.months + "/60 months"].filter(Boolean).join(" · ")
                  : layer.fog
                  ? ["Fog potential", quantities[layer.fog.quantity][0], layer.unit, layer.fog.status.partial &&
                      "Partial CERRA · " + layer.fog.status.months + "/60 months"].filter(Boolean).join(" · ")
                  : layer.dynamicsScope && entry?.frame
                  ? [layer.title, dynamicsFrameText(layer,entry.frame)].join(" · ")
                  : entry?.frame?.historySources
                  ? [layer.title, coveragePercent(entry.frame.coverage) + " scored",
                      entry.frame.proxyCoverage > 0 && coveragePercent(entry.frame.proxyCoverage) + " median height only",
                      entry.frame.selectedInputs > 1 && entry.frame.singleInputCoverage > 0 &&
                        coveragePercent(entry.frame.singleInputCoverage) + " one input only"].filter(Boolean).join(" · ")
                  : layer.id.startsWith("eco-") && entry?.frame
                  ? [layer.title, Number.isFinite(entry.frame.coverage) && entry.frame.coverage.toFixed(1) + "% coverage"].filter(Boolean).join(" · ")
                  : frameDescription(entry, layer))}</div>
                <GapMapKey policy={layer.gapFill} quality={entry?.frame?.gapQuality} showDataAge={showDataAge} />
                {ecology && !split && !rain && <MapScale stops={layer.ndviSeries?.views?.[monthlyView]?.legend ?? layer.legend} />}
              </>}
              {imageryNote}
              {restorationNote}
              {ecology && !still && !localReading && <ResultKeys results={results} inspect={setFieldRequest}/>}
            </MapDatePanel>
            {cacheProgress && <div className="map-status" role="status">
              <span>Preparing {cacheProgress.done.toLocaleString()} of {cacheProgress.total.toLocaleString()} maps for this view…</span>
              <progress aria-label="Playback cache" value={cacheProgress.done} max={cacheProgress.total || 1} />
            </div>}
            {!cacheProgress && loading && <div className="map-status" role="status">{playing ? "Buffering the next map…" : "Loading map tiles"}</div>}
          </section>
          {!drawingRegion && <MapNoteEditor notes={notes} />}
        </div>
        {drawingRegion && <MapNoteEditor notes={notes} mainMap={mainMap} leftMap={leftMap}/>}
        {fire.labels.error && <div className="error" role="alert">{fire.labels.error} <button onClick={fire.labels.retry}>Retry</button></div>}
        {terrainError && <div className="error" role="alert">{terms(terrainError)} <button onClick={() => setTerrainError("")}>Dismiss</button></div>}
        {imageryFailed && <div className="error" role="alert">
          Online imagery switched off. Check your connection or try the IGN service again later.{" "}
          <button onClick={() => updateReference(imageryReference.id, { enabled: true })}>Retry imagery</button>{" "}
          <button onClick={() => setImageryFailed(false)}>Dismiss</button>
        </div>}
        {error && <div className="error" role="alert">{terms(error)} <button onClick={() => {
          if (fireFrames) changeFireMode(null);
          else seek(wanted ?? Math.max(position, 0));
        }}>{fireFrames ? "Return to timeline" : "Retry date"}</button></div>}
        {playable && !fireFrames && !localReading && !drawingRegion && (
          <section className="timeline" aria-label="Timeline" data-more={timeOptions}>
            <div className="timeline-tools">
              <div className="timeline-playback">
                <div className="transport">
                  <button onClick={() => seek(previous)} disabled={previous === -1} title="Previous frame" aria-label="Previous frame">‹</button>
                  <button className="play" onClick={togglePlay} disabled={!canPlay}>
                    <span className="play-icon" aria-hidden="true">{playing ? "Ⅱ" : "▶"}</span>
                    {playing ? "Pause" : "Play"}
                  </button>
                  <button onClick={() => seek(following)} disabled={following === -1} title="Next frame" aria-label="Next frame">›</button>
                  <label className="loop"><input type="checkbox" checked={loop} onChange={(event) => setLoop(event.target.checked)} /> Loop</label>
                </div>
                <label className="speed" title="Probe readings pause above 4 fps">Speed
                  <input type="range" min="1" max={MAX_PLAYBACK_FPS} value={fps} aria-label="Playback speed" onChange={(event) => setFps(Number(event.target.value))} />
                  <span>{fps} fps</span>
                </label>
                <button type="button" className="compact-tools" aria-expanded={timeOptions}
                  onClick={() => setTimeOptions(!timeOptions)}>Dates &amp; speed</button>
              </div>
              {layer.mixedCadence && <label className="landsat-playback" title="Use the timeline slider to inspect every month.">
                <input type="checkbox" checked={skipSparseLandsat} onChange={(event) => {
                  setPlaying(false);
                  setSkipSparseLandsat(event.target.checked);
                }} />
                Skip Landsat months below {MIN_LANDSAT_PLAYBACK_COVERAGE}% coverage
              </label>}
              {dynamic && (
                <div className="filters">
                  {layer.ndviSeries ? (
                    <select aria-label="Timeline cadence" value={cadence} onChange={(event) => {
                      if (event.target.value === "same-season" && entry?.date) setMonthDay(entry.date.slice(5));
                      setCadenceChoice(event.target.value);
                    }}>
                      <option value="regular">{monthly ? "Monthly" : layer.mixedCadence ? "Monthly, then every three days" : "Every three days"}</option>
                      <option value="same-season">Same time each year</option>
                    </select>
                  ) : (
                    <select aria-label="Timeline cadence" value={filter === "all" ? cadence : layer.kind === "weather" ? "daily" : "captures"} disabled={filter !== "all"} onChange={(event) => setCadenceChoice(event.target.value)}>
                      <option value="slots">Twice weekly</option>
                      <option value={layer.kind === "weather" ? "daily" : "captures"}>{layer.kind === "weather" ? "Daily weather" : "Capture dates"}</option>
                    </select>
                  )}
                  {seasonalComparison ? <MonthAndDay value={monthDay} onChange={setMonthDay} monthOnly={monthly} /> : <select aria-label="Season or month" value={filter} onChange={(event) => setFilter(event.target.value)}>
                    <option value="all">All months</option>
                    {["winter", "spring", "summer", "autumn"].map((item) => <option value={item} key={item}>{item[0].toUpperCase() + item.slice(1)}</option>)}
                    {monthOptions.map(([value, name]) => <option value={value} key={value}>{name} across years</option>)}
                  </select>}
                </div>
              )}
            </div>
            <input className="scrubber" type="range" min="0" max={scrubberMax} value={scrubberPosition} disabled={series.length < 2}
              style={{ "--timeline-progress": (scrubberMax ? 100 * scrubberPosition / scrubberMax : 0) + "%" }}
              aria-label="Timeline position" aria-valuetext={entry?.frame?.fog ? entry.label : entry?.date || "No date"} onChange={(event) => seek(Number(event.target.value))} />
            {ticks.length > 0 && <div className="timeline-ticks" aria-hidden="true">
              {ticks.map(({ label, position: tickPosition }) => <span className="timeline-tick" key={label}
                style={{ "--tick-position": tickPosition + "%" }}>{label}</span>)}
            </div>}
            {!layer.fog && !layer.atmosphere && <TimelineInterval key={layer.id} layer={layer} range={range} onChange={setRange}
              count={timelineCount} skipped={skippedMonths} lastEntry={series.at(-1)} />}
            {satelliteGaps && <p className="timeline-coverage">Captures in {capturedYears} of {years} years. Twice-weekly import is incomplete.</p>}
          </section>
        )}
      </main>
      {(ecology || fire.open) && <AnalysisDock panel={panel} showPanel={showPanel} editorId={editorId} manifest={manifest} metricRequest={metricRequest} fogProfile={fogProfile} atmosphereProfile={atmosphereProfile}
        results={results} openStudy={openStudy} analysisNote={analysisNote} selectNote={notes.select}
        split={split} still={still} layer={layer} layers={analysisLayers}
        resultReference={resultReference} backgrounds={backgrounds} chooseResultReference={chooseResultReference}
        requestMap={setFieldRequest} requestMetric={setMetricRequest}
        localTerrain={{regions:fogRegions, player:mainMap, click:terrainClick, publish:setTerrainReading, in3D,
          enhanced:enhanced && !lidarIssue, launch:results.launch, showResult,
          targetRegion:analysisRegion, onRegionChange:notes.select,
          scales:results.state.terrain.scales, setScale:results.setScale}}
        localFog={ecology && {regions:fogRegions, region:results.launch?.row?.region || fog.settings.region,
          targetRegion:analysisRegion, onRegionChange:notes.select,
          initialKey:results.launch?.row?.key, mechanism:results.launch?.mode || layer?.fog?.type || "all", showResult,
          scales:results.state.fog.scales, setScale:results.setScale,
          frame:layer?.fog && fog.settings.source === "cerra" ? entry?.frame : null, setup:localSetup, setSetup:setLocalSetup}}
        terrainFilter={terrainFilter} terrainCompare={terrainCompare}
        selection={selection} setSelection={setSelection} notes={notes.saved} fire={fire}
        selectEvent={selectEvent} currentDate={entry?.date} layerId={layerId} player={mainMap} chooseLayer={chooseLayer}
        prepare={prepare} preparation={preparation} ecology={ecology}>
        {fire.open && <WildfirePanel fire={fire} prepareFire={regionalPreparation} rois={notes.saved.filter(note => note.geometry.type === "Polygon")}
          mode={fireMode} day={fireDay} setMode={changeFireMode} select={selectFire}
          selectOption={fire.selectOption} locate={feature => mainMap?.locateFeature(feature)} />}
      </AnalysisDock>}
    </div>
  );
}

function App() {
  const [archives, setArchives] = useState(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [archiveId, setArchiveId] = useState("");
  const [loaded, setLoaded] = useState(null);
  const [importedLayers, setImportedLayers] = useState([]);
  const [showContext, setShowContext] = useState(() => Boolean(readPreferences().showContext));
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const cameras = useRef(new Map());
  const terrain = useTerrain(archiveId === "andarax", reload);
  const importArea = archiveId === "andarax" ? "andarax" : "al20";
  const hasAlhama = archiveId === "andarax" && archives?.some(item => item.id === "alhama");
  const groups = useMemo(() => loaded ? layerGroups(loaded.manifest, loaded.id) : [], [loaded]);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    getJSON("/api/archives", controller.signal).then(({ archives: items }) => {
      const approved = items.find((item) => item.id === "andarax");
      const available = approved ? items.filter((item) => item.id !== "andarax-draft") : items;
      setArchives(available);
      const requested = new URLSearchParams(location.search).get("area");
      const preferred = available.find((item) => item.id === requested)
        || approved || available.find((item) => item.id === "al20" && item.satelliteCaptures > 1)
        || available.find((item) => item.satelliteCaptures > 1) || available[0];
      setArchiveId((current) => available.some((item) => item.id === current) ? current : preferred?.id || "");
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
    // A missing optional field survey must never block the main map.
    const survey = hasAlhama ? getJSON("/api/archives/alhama", controller.signal).catch(() => null) : null;
    Promise.all([getJSON("/api/archives/" + archiveId, controller.signal), survey])
      .then(([manifest, alhama]) => {
        if (!controller.signal.aborted)
          setLoaded({ id: archiveId, manifest: regionalManifest(manifest, archiveId, alhama), reload });
      })
      .catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [archiveId, reload, hasAlhama]);

  return (
    <div className="app">
      <MapImportProvider key={importArea} area={archives ? importArea : null}
        loadMaps={(chosen) => { setArchiveId(importArea); setImportedLayers(chosen); setReload((value) => value + 1); }}>
        <header className="header">
          <div className="brand">
            <div className="brand-mark" aria-hidden="true"><i /><i /><i /></div>
            <div><p>Algarroba</p><h1>{archiveId === "andarax" ? "Landscape viewer" : "Landscape time-lapse"}</h1></div>
          </div>
          <div className="archive-tools">
            <button type="button" className="study-open" aria-haspopup="dialog" onClick={() => setPreviewOpen(true)}>
              <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" aria-hidden="true">
                <path d="M2 5l5-3 6 3 5-3v13l-5 3-6-3-5 3zM7 2v13m6-10v13" />
              </svg> Study area
            </button>
            {archives?.length > 0 && <label>Archive <select aria-label="Map area" value={archiveId}
              onChange={(event) => setArchiveId(event.target.value)}>
              {archives.map((archive) => <option key={archive.id} value={archive.id}>{archive.title}</option>)}
            </select></label>}
            <span className="offline"><i /> Local archive</span>
            <button onClick={() => setReload(reload + 1)} title="Read the latest locally prepared archive">Reload archive</button>
            {archives && <ImportPanel
              layerGroups={loaded?.id === importArea ? groups : []}
              loadedRevision={loaded?.id === importArea ? loaded.manifest.dataRevision ?? loaded.manifest.revision : null}
              loadedSeries={loaded?.id === importArea ? loaded.manifest.ndviSeriesRevisions : null}
              loadedWildfires={loaded?.id === importArea ? loaded.manifest.wildfires?.revision : null} />}
          </div>
        </header>
        {previewOpen && <StudyPreview close={changed => {
          setPreviewOpen(false);
          if (changed === true) { setImportedLayers([]); setReload(v => v + 1); }
        }} />}
        {error && <p className="app-message" role="alert">{terms(error)}</p>}
        {!archives && !error && <p className="app-message">Opening the local map archive…</p>}
        {archives?.length === 0 && <section className="app-message"><h2>Prepare a map archive</h2><p>Use Map import to start preparing the {terms("AL20")} maps.</p></section>}
        {loaded && loaded.id === archiveId && (
          <>
            <div className="coverage">{terms(loaded.manifest.subtitle)}</div>
            {loaded.manifest.regional?.ids.length === 0 ?
              <p className="app-message">No active municipalities. <button onClick={() => setPreviewOpen(true)}>Choose a study area</button></p> :
            <Viewer key={`${loaded.id}_${loaded.manifest.revision}_${loaded.reload}`} archiveId={loaded.id} manifest={loaded.manifest} groups={groups}
              preferredLayers={loaded.id === importArea ? importedLayers : []}
              previewOpen={previewOpen}
              showContext={showContext} setShowContext={setShowContext} cameras={cameras.current} terrain={terrain} />}
          </>
        )}
      </MapImportProvider>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
