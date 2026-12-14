import React, { useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { layerStatus, osmStatus } from "./layer-status.js";
import { osmDetails, osmDefaults } from "./terrain-osm.js";
import { terms, hintTerms } from "./terms.jsx";
import { LayerHint } from "./layer-hint.jsx";
import { MapHistory, statusRange, statusDate } from "./map-history.jsx";
import { MapImports } from "./map-imports.jsx";
import { LayerActions } from "./layer-actions.jsx";
import "./layer-status.css";

function description(source, preprocessing, processing, use, compare) {
  return { source, preprocessing, processing, use, compare };
}

const shadedRelief = description(
  "IGN digital terrain elevations",
  "A terrain model places bare-ground elevations on a regular grid.",
  "A simulated light source shades the slopes and highlights the shape of the terrain.",
  "Follow ridges, gullies and valley edges. Brightness represents simulated illumination.",
  "Elevation gives height in metres. Slope gives the steepness in degrees.",
);

const guides = {
  topography: description(
    "IGN / CNIG raster topographic maps",
    "The map combines contours, roads, paths, waterways and place names.",
    "The viewer caches map tiles for offline use and clips them to the selected study outline where available.",
    "Orient yourself and identify features while viewing the satellite layers.",
    "IGN topography at 1:25,000 gives finer cartographic detail in Andarax. Aerial photographs show the landscape during specific surveys.",
  ),
  "topography-wide": description(
    "IGN / CNIG raster topographic maps",
    "Official contours, roads, paths and geographic names are rendered as a reference map.",
    "The original Alhama field-map package retains a wider extract extending to Rágol.",
    "See the location of Alhama, surrounding terrain and the Rágol station in one view.",
    "The local topographic map gives a closer view of Alhama. The elevation layer supplies numeric heights.",
  ),
  mtn25: description(
    "IGN / CNIG Mapa Topográfico Nacional at 1:25,000.",
    "IGN renders the national topographic data with paths, place names, contours and shaded terrain.",
    "The viewer stores the full map as local 4 m tiles. Opacity adjusts the whole reference map.",
    "Zoom in to trace local paths, ravines and contour lines around places such as Serbalillo and Terque.",
    "The standard topographic map provides a regional overview. OpenStreetMap lets you select individual features over satellite imagery.",
  ),
  osm: description(
    "OpenStreetMap contributors, via the Geofabrik Andalucía extract.",
    "Contributors map settlement names, residential areas, transport routes and channels. Coverage varies by place.",
    "The viewer clips these features to the study outline and stores them as offline vector tiles. Settlement outlines follow mapped residential areas. Watercourses include rivers, streams, canals, drains and ditches.",
    "Locate features on the greenness map. The same snapshot appears on every date. A mapped channel may be dry.",
    "IGN topography includes contours and shaded relief. The separate Watercourses layer uses IGN hydrography.",
  ),
  ndvi: description(
    "Copernicus Sentinel-2 Level-2A red and near-infrared bands from Element 84 Earth Search",
    "The Level-2A source provides surface reflectance. The regional import uses scene quality to screen clouds and shadows.",
    "NDVI is the difference between near-infrared and red reflectance divided by their sum. Each capture keeps its original date and usable footprint.",
    "Inspect greenness at an actual acquisition date. Compare the same season when studying changes across years.",
    "Three-day NDVI gives a regular timeline with short gaps estimated. NDMI responds to vegetation and surface moisture.",
  ),
  "ndvi-filled": description(
    "Locally saved Copernicus Sentinel-2 greenness captures from Element 84 Earth Search",
    "The inputs are clear pixels from dated NDVI maps, including available supplemental captures.",
    "The viewer carries forward the last clear pixel where a new observation is missing. The first map may draw on later captures. Show observation age highlights older values.",
    "Follow broad vegetation patterns through sparse dates and check pixel age when looking for change.",
    "Raw NDVI shows the usable part of one capture. Three-day NDVI uses nearby dates on both sides for short gaps.",
  ),
  "ndvi-3day-saved": description(
    "Locally saved Copernicus Sentinel-2 Level-2A from Element 84 Earth Search, including supplemental observations",
    "Clear 10 m data within each 30 m cell is averaged where at least six of the nine subpixels are valid.",
    "Clear daily values are combined by median in three-day windows. Empty pixels use clear observations on both sides within a 28-day span when available.",
    "Compare seasonal or long-term greenness patterns. Use the evidence band and source days in the GeoTIFF to distinguish measurements from estimates.",
    "Raw NDVI retains the individual 10 m footprints. HLS three-day NDVI also draws on Landsat observations on a common 30 m grid.",
  ),
  "ndvi-3day-hls": description(
    "NASA Harmonized Landsat and Sentinel-2 (HLS) v2.0 L30 and S30 surface reflectance. The viewer downloads it from NASA Earthdata (LP DAAC) or the Microsoft Planetary Computer public mirror from 2020.",
    "NASA puts both sensor families on a common 30 m grid and adjusts reflectance for atmosphere, viewing geometry and spectral differences. The import screens out poor-quality pixels using HLS flags.",
    "The viewer calculates daily NDVI from red and near-infrared reflectance. Both NDVI builds reuse these daily crops. Only the three-day layer combines them into three-day windows and estimates short gaps from observations on both sides.",
    "Compare greenness through time with measurements from both satellite families. Use the quality bands and validation report to check estimated pixels and source dates.",
    "Saved three-day NDVI draws on locally available Sentinel-2 captures. HLS uses both missions at 30 m to add clear observations when available.",
  ),
  "ndvi-monthly-fused": description(
    "Daily NASA HLS v2.0 via Earthdata (LP DAAC) from April 2013, USGS Landsat Collection 2 Level-2 via Microsoft Planetary Computer and Copernicus Sentinel-2 Level-2A via Element 84 Earth Search. Landsat 5/7 covers the early years from 2008.",
    "Quality-screened daily observations share the approved 30 m grid. NASA harmonizes HLS reflectance across sensors. The viewer checks adjustments for the other observations against paired dates.",
    "The viewer checks monthly coverage using saved observations, historical Landsat and HLS. It requests extra originals for sparse coverage and calibration, including former cutouts. Each month uses the median of clear, distinct dates. Only validated short gaps receive estimates.",
    "Compare monthly greenness since 2008 or view the difference from the usual value for the same calendar month.",
    "Three-day HLS shows short-term changes. Monthly NDVI works directly from daily observations. Use Observed only and Evidence to distinguish measurements from estimates and download the validation report and GeoTIFF for analysis.",
  ),
  rgb: description(
    "Copernicus Sentinel-2 Level-2A red, green and blue bands from Element 84 Earth Search",
    "The satellite product provides corrected surface reflectance. Scene quality flags identify usable observations.",
    "The viewer combines visible bands to form a dated natural-colour image and stretches reflectance for display.",
    "Identify visible vegetation, bare ground, settlements and the context of a particular acquisition.",
    "NDVI quantifies greenness from red and near-infrared reflectance. Aerial photographs can show finer detail for survey dates.",
  ),
  ndmi: description(
    "Copernicus Sentinel-2 Level-2A near-infrared and shortwave-infrared bands from Element 84 Earth Search",
    "The two inputs are aligned at 20 m and screened using scene quality.",
    "The viewer calculates the normalized difference moisture index from near-infrared and shortwave-infrared reflectance.",
    "Compare how moist or dry vegetation appears. Vegetation cover and exposed ground also affect the signal.",
    "NDVI primarily describes greenness. Rainfall shows water supplied by precipitation over a period.",
  ),
  aerial: description(
    "IGN / CNIG historical American Series B and recent PNOA aerial photographs",
    "Orthorectification corrects the position of features for camera geometry and terrain.",
    "The viewer displays the individual photographic campaigns at their recorded dates.",
    "Compare terraces, buildings and other visible landscape features between the historical and recent photographs.",
    "Natural-colour satellite imagery offers more dates at a coarser scale. Land-cover surveys show classified polygons.",
  ),
  "al20-pnoa-current": description(
    "IGN / CNIG PNOA recent aerial orthophoto mosaic",
    "Aerial photographs are geometrically corrected and mosaicked across neighbouring flights.",
    "The import clips the aerial mosaic and saves local display tiles.",
    "Inspect recent visible detail such as terraces, tracks, walls and buildings. Adjacent parts of the mosaic may come from different flights.",
    "Historical Series B shows an earlier aerial survey. Natural-colour Sentinel-2 adds dated views over time.",
  ),
  "al20-ams-series-b": description(
    "IGN / CNIG American Series B aerial survey from 1956–57",
    "The historical photographs are aligned to a geographic grid and assembled as a mosaic.",
    "The viewer clips the historic image and tiles it for offline viewing.",
    "Look for historical terraces, settlements and land-use patterns and compare them with recent aerial coverage.",
    "The current PNOA mosaic shows recent detail. Land-cover surveys record mapped categories for their survey dates.",
  ),
  elevation: description(
    "IGN digital terrain model",
    "The provider represents bare-ground height on a regular grid.",
    "The viewer clips the elevation grid and maps metres above sea level to colours.",
    "Read elevation zones and compare terrain height across the study area.",
    "Shaded relief reveals surface shape. Slope is derived from how rapidly elevation changes.",
  ),
  relief: shadedRelief,
  hillshade: shadedRelief,
  slope: description(
    "IGN digital terrain model",
    "The source grid gives elevations at consistently spaced positions.",
    "The layer derives local steepness from elevation differences and displays it in degrees.",
    "Find flat ground, steep slopes and breaks in slope at the resolution of the terrain grid.",
    "Aspect gives the direction a slope faces. Elevation gives its height above sea level.",
  ),
  aspect: description(
    "IGN digital terrain model",
    "The source elevations are arranged on a regular terrain grid.",
    "The layer derives the downslope direction in degrees clockwise from north. Zero and 360 both represent north.",
    "Compare slope exposure when looking at differences in sunshine, moisture and vegetation.",
    "Slope measures steepness. Shaded relief shows how terrain would look under one simulated light direction.",
  ),
  runoff: description(
    "IGN MDT05 elevations from the Alhama field-map package",
    "The terrain model routes potential surface flow downslope and estimates the contributing area.",
    "The layer shows modelled routes with at least two hectares of upstream contributing area.",
    "Screen for places where surface water could concentrate and compare them with conditions observed in the field.",
    "Mapped watercourses show channels from a survey inventory. This terrain model can indicate additional potential paths.",
  ),
  soils: description(
    "The soil survey supplied with this archive. AL20 and Andarax use the LUCDEME survey.",
    "Soil mapping units are represented as polygons and can include mixtures of soil types.",
    "The viewer clips those units to the study area and retains the source attributes for download.",
    "Compare broad soil groups and plan where to verify them with local field observations.",
    "Land-cover surveys describe what covers the surface. Slope and elevation describe the shape of the terrain.",
  ),
  watercourses: description(
    "The mapped hydrography supplied with this archive. The regional inventory comes from IGN / CNIG.",
    "The source represents channel locations and connections as lines.",
    "The viewer clips the lines to the study area and displays them over the reference map.",
    "Locate rivers and ravines, including channels that may carry water only seasonally.",
    "Potential runoff paths are calculated from terrain. Rainfall shows the amount of precipitation over a date or period.",
  ),
  "land-cover": description(
    "Dated land-cover surveys from the source archive. The regional series uses REDIAM MUCVA25.",
    "The survey assigns surface-cover or land-use classes to mapped polygons.",
    "The viewer groups related classes with a common colour palette and retains the survey dates.",
    "Compare mapped forest, shrubland, agriculture and other broad cover classes between surveys.",
    "NDVI tracks greenness more frequently. Aerial photographs help you inspect visible features within the survey polygons.",
  ),
  ragol: description(
    "AEMET station 6312E at Rágol",
    "The field-map package contains daily station observations.",
    "The viewer locates the station and lists its recorded rainfall and temperature extremes.",
    "Inspect local measured weather and compare it with conditions around the relevant acquisition dates.",
    "The weather grids show broader spatial patterns. The station records conditions at one point.",
  ),
};

const weatherSources = {
  pti: ["CSIC PTI-grid daily weather data", "PTI-grid supplies regional gridded estimates on its published spacing.", "ERA5-Land combines a land model with a reanalysis."],
  "era5-land": ["Copernicus ERA5-Land land reanalysis", "ERA5-Land estimates gridded conditions using a land model driven by atmospheric reanalysis.", "PTI-grid supplies a regional weather grid with its own spacing and coverage."],
};

const weatherVariables = {
  rain: ["Daily maps show rainfall in millimetres. Twice-weekly windows sum the complete daily values.",
         "Compare wet and dry periods with later changes in greenness.",
         "A station can show rainfall at its specific location."],
  tmin: ["The daily layer reports the lowest temperature in degrees Celsius. A twice-weekly window takes the lowest daily value.",
         "Compare cold nights, elevation effects and potential periods of frost.",
         "Maximum temperature describes the warmest part of the same period."],
  tmax: ["The daily layer reports the highest temperature in degrees Celsius. A twice-weekly window takes the highest daily value.",
         "Compare periods of heat and possible temperature stress.",
         "Minimum temperature describes the coldest part of the same period."],
};

function guideFor(layer) {
  if (layer.mixedCadence) return description(
    "USGS Landsat 5, 7 and 8 Collection 2 Level-2 via Microsoft Planetary Computer (2008–2016), followed by locally saved Copernicus Sentinel-2 Level-2A from Element 84 Earth Search (2017 onward).",
    "Both datasets are on the 30 m study grid. Landsat surface reflectance is scaled and filtered with QA_PIXEL and QA_RADSAT for clouds, shadows, snow, missing scans and saturation. Sentinel-2 aggregates at least six clear 10 m subpixels per cell.",
    "Each Landsat month uses a median across clear observed dates. Each Sentinel-2 three-day window uses clear observations and bounded interpolation over short gaps. The NDVI validation and 2017 overlap reports describe the transition.",
    "Follow seasonal change across years or compare the same time of year. Check source, clear-date counts and coverage before interpreting changes near 2017.",
    "The HLS three-day layer harmonizes more recent Landsat and Sentinel-2 observations. The Wildfires comparison uses individual clear before and after observations and excludes interpolated pixels.",
  );
  if (guides[layer.id]) return guides[layer.id];
  const weather = /^(pti|era5-land)-(rain|tmin|tmax)$/.exec(layer.id);
  if (weather) {
    const [source, preprocessing, otherGrid] = weatherSources[weather[1]];
    const [processing, use, comparison] = weatherVariables[weather[2]];
    return description(source, preprocessing, processing, use, otherGrid + " " + comparison);
  }
  return description(layer.source, null, layer.note || "Prepared for the selected study area.",
    "Read the layer alongside its legend and source information.", null);
}

const wildfireLayer = { id: "wildfires", title: "Wildfires" };
const toneIcons = { ready: "✓", running: "◐", warning: "!", failed: "!", muted: "○" };

function StatusMark({ status, pill = false, passive = false }) {
  if (!status?.label) return null;
  const tone = status.tone || "muted";
  return <span className={"layer-status-mark" + (pill ? " layer-status-pill" : "")} data-tone={tone}>
    <span aria-hidden="true">{toneIcons[tone] || toneIcons.muted}</span><span>{terms(status.label, passive)}</span>
  </span>;
}

function LayerRowText({ item, status }) {
  const through = statusDate(status.history?.through);
  const missing = status.badge.label === "Update needed" && status.history?.missingCaptures;
  return <span className="layer-row-text">
    <span className="layer-row-title">{hintTerms(item.title)}</span>
    {status.sourceSummary && <span className="layer-row-source">{hintTerms(status.sourceSummary)}</span>}
    <span className="layer-row-status">
      <StatusMark status={status.badge} pill passive />
      {missing > 0 ? <span className="layer-row-missing">{missing.toLocaleString("en-GB")} missing</span>
        : through && <span className="layer-row-through">Through {through}</span>}
    </span>
  </span>;
}

function StatusCell({ status }) {
  return <>
    <StatusMark status={status} />
    {status?.detail && <span className="layer-checkpoint-detail">{terms(status.detail)}</span>}
  </>;
}

const checkpoints = [
  ["access", "Source access", "Shows whether the provider requires an account. Public imagery can be requested without signing in. The provider checks any required token when a download starts."],
  ["onDisk", "On this PC", "Shows which files the archive can confirm are saved locally. You can have a finished map even if the original image files are unavailable."],
  ["inMaps", "Maps built", "Shows whether this source contributed to the version loaded in the viewer. An update can use newer captures from disk."],
];
const viewerHint = "A selected layer is on the map. A layer that is ready to display can be selected now. Overlays can be switched on independently.";

function InputMatrix({ inputs }) {
  return <div className="layer-input-scroll">
    <table className="layer-input-table">
      <thead><tr>
        <th scope="col">Data source</th>
        {checkpoints.map(([field, label, hint]) => {
          const heading = field === "inMaps" ? "In built maps" : label;
          return <LayerHint key={field} as="th" scope="col" hint={hint} label={heading} aria-label={heading}>
            {heading}
          </LayerHint>;
        })}
      </tr></thead>
      <tbody>{inputs.map((input) => <tr key={input.name + input.provider}>
        <th scope="row">
          <span className="layer-input-name">{terms(input.name)}</span>
          {input.provider && input.provider !== input.name && <span className="layer-input-provider">{terms(input.provider)}</span>}
        </th>
        {checkpoints.map(([field, label, hint]) => <LayerHint key={field} as="td" hint={hint} label={label} indicator={false}>
          <StatusCell status={input[field]} />
        </LayerHint>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

function LayerCheckpoints({ input, inViewer }) {
  return <dl className="layer-checkpoints">
    {[...checkpoints, ["viewer", "In viewer", viewerHint]].map(([field, label, hint]) => (
      <LayerHint key={field} label={label} hint={hint}>
        <dt>{label}</dt>
        <dd><StatusCell status={field === "viewer" ? inViewer : input[field]} /></dd>
      </LayerHint>
    ))}
  </dl>;
}

function LayerUpdate({ update }) {
  if (!update) return null;
  const dates = statusRange(update.from, update.through);
  const checked = statusDate(update.checkedDate);
  return <div className="layer-status-update" data-tone={update.tone || "muted"}>
    <strong>{terms(update.label)}</strong>
    {(update.nextProvider || dates || checked) && <p>
      {terms([update.nextProvider, dates, checked && "Last attempt " + checked].filter(Boolean).join(" · "))}
    </p>}
    {update.detail && <p>{terms(update.detail)}</p>}
  </div>;
}

function ProcessingGuide({ item, activeFrame }) {
  const guide = guideFor(item);
  const scenes = activeFrame?.sourceIds?.filter((scene) => typeof scene === "string" && !scene.includes("/"));
  return <details className="layer-processing">
    <summary>Processing and validation</summary>
    <dl>
      {[
        ["Source data", guide.source],
        ["Pre-processing", guide.preprocessing],
        ["Viewer processing", guide.processing],
        ["Use for", guide.use],
        ["Compare with", guide.compare],
      ].map(([label, text]) => text && <div key={label}><dt>{label}</dt><dd>{terms(text)}</dd></div>)}
    </dl>
    {(item.source || item.resolution) && <p className="layer-help-meta">
      {terms([item.source, item.resolution && item.resolution + " source grid"].filter(Boolean).join(" · "))}
    </p>}
    {scenes?.length > 0 && <p className="layer-help-meta">Displayed source scenes {terms(scenes.join(", "))}</p>}
    {activeFrame?.interval === "month" && <p className="layer-help-meta">
      {activeFrame.periodStart} to {activeFrame.periodEnd}
      {activeFrame.sourceDates && <> · {activeFrame.sourceDates.length} clear dates</>}
      {activeFrame.acquisitions && <> · {activeFrame.acquisitions.length} contributing Landsat scenes</>}
    </p>}
    {item.ndviSeries && <p className="layer-help-meta">Source dates and validation details are available with the map.</p>}
    {item.sourceUrl && <a className="layer-source-link" href={item.sourceUrl} target="_blank" rel="noreferrer">Source documentation ↗</a>}
  </details>;
}

function OsmOptions({ terrain, reference, updateReference }) {
  const { status, error, busy, action } = terrain;
  const meta = status?.osm;
  const preferences = terrain.osmPreferences;
  const running = status?.state === "running" || status?.state === "pausing";
  if (!meta?.studyOverlay) {
    const resume = ["paused", "failed"].includes(status?.state);
    return <div className="osm-prepare">
      <p>{!status ? "Checking local maps…" : running ? status.stage : meta
        ? "Prepare the study area from the saved Andalucía extract. The surroundings stay available."
        : "Prepare the offline maps once for both 2D and 3D. The viewer reuses any saved terrain and Andalucía extract."}</p>
      {(error || status?.error) && <p className="import-notice" role="alert">{error || status.error}</p>}
      {running && <p role="status">{status.detail}</p>}
      {status && !running && <button className="layer-primary" type="button" disabled={busy}
        onClick={() => action(resume ? "resume" : "start")}>{resume ? "Resume preparation" : "Prepare OpenStreetMap"}</button>}
    </div>;
  }
  function toggle(key) {
    const next = { ...reference, [key]: !reference[key] };
    next.enabled = osmDetails.some(([option]) => next[option]);
    updateReference("osm", next);
  }
  return <section className="osm-options" aria-label="OpenStreetMap details">
    <div className="osm-heading">
      <strong>Inside the study area</strong>
      <button type="button" onClick={() => updateReference("osm", { ...osmDefaults, enabled: true })}>Reset details</button>
    </div>
    <div className="osm-choices">
      {osmDetails.map(([key, name, color]) => <label key={key}>
        <input type="checkbox" checked={reference[key]} onChange={() => toggle(key)} />
        <span className={"osm-sample " + key} aria-hidden="true" style={{ color }}>{key === "places" && "Aa"}</span>
        {name}
      </label>)}
    </div>
    <p>Zoom in for smaller villages, streets and paths. Blue lines show mapped channels, which may be dry.</p>
    <p>Prepared {statusDate(meta.preparedAt)} · Same features on every date.</p>
    {preferences.error ? <div className="import-notice" role="alert">
      {preferences.error} <button type="button" onClick={preferences.retry}>Retry</button>
    </div> : <p role="status">{preferences.saving ? "Saving…" : "Visibility, details and opacity save automatically on this PC."}</p>}
  </section>;
}

function LayerGuide({ detail, item, status, id, activeFrame, active, reference, updateReference, terrain, imports, dismiss, keepOpen, closeLater }) {
  const { anchor, pinned, trigger } = detail;
  const opacity = useRef(null);
  const amount = reference?.opacity;
  const closeButton = useRef(null);
  useEffect(() => {
    if (pinned) (opacity.current ?? closeButton.current)?.focus({ preventScroll: true });
  }, [pinned, item.id]);
  const inputs = status.inputs || [];
  const desiredWidth = inputs.length > 1 ? 640 : 530;
  const width = Math.min(desiredWidth, Math.max(Math.min(340, window.innerWidth - 24), window.innerWidth - anchor.right - 20));
  const left = Math.max(12, Math.min(anchor.right + 8, window.innerWidth - width - 12));
  const mapArea = trigger.closest(".workspace")?.querySelector(".maps")?.getBoundingClientRect();
  const upper = Math.max(12, (mapArea?.top ?? 0) + 8);
  const lower = Math.max(upper + 80, Math.min(window.innerHeight - 12, (mapArea?.bottom ?? window.innerHeight) - 8));
  const desiredHeight = (inputs.length > 1 ? 555 : 480)
    + (reference ? 34 : 0) + (item.id === "osm" ? 100 : 0) + (status.history.sourceDates?.length ? 55 : 0);
  const top = Math.max(upper, Math.min(anchor.top - 8, lower - desiredHeight));
  const overlay = reference || item.id === "wildfires";
  const inViewer = active ? { label: overlay ? "Overlay visible" : "Selected", tone: "ready" }
    : status.ready ? { label: overlay ? "Overlay hidden" : "Ready to display", tone: "muted" }
      : { label: "Not loaded", tone: "muted" };

  return createPortal(
    <div id={id} role="dialog" aria-labelledby={id + "-title"}
      className="layer-help layer-status-card" style={{ width, left, top, maxHeight: lower - top }}
      onPointerEnter={keepOpen} onPointerLeave={closeLater} onBlur={(event) => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) closeLater();
      }}>
      <div className="layer-card-heading">
        <div>
          <strong id={id + "-title"}>{terms(item.title)}</strong>
          {(status.sourceSummary || item.resolution) && <p>
            {terms([status.sourceSummary, item.resolution && item.resolution + " grid"].filter(Boolean).join(" · "))}
          </p>}
        </div>
        <div className="layer-card-actions">
          <StatusMark status={status.badge} pill />
          <button className="layer-close-card" ref={closeButton} type="button" aria-label="Close layer details"
            onClick={() => dismiss(true)}>×</button>
        </div>
      </div>
      {item.id === "osm"
        ? <OsmOptions terrain={terrain} reference={reference} updateReference={updateReference} />
        : imports && <LayerActions imports={imports} status={status} item={item} dismiss={dismiss} />}
      {reference && status.ready && <label className="reference-opacity">
        <span>Opacity</span>
        <input ref={opacity} type="range" min="0" max="100" value={amount}
          aria-label={item.title + " opacity"} aria-valuetext={amount + "%"}
          onChange={(event) => updateReference(item.id, { opacity: Number(event.target.value) })} />
        <output>{amount}%</output>
      </label>}
      {inputs.length > 0 && <div className="layer-status-sources">
        <strong className="layer-section-title">Source data</strong>
        {inputs.length === 1 ? <>
          <p className="layer-source-origin">
            {terms(inputs[0].name)}{inputs[0].provider && inputs[0].provider !== inputs[0].name && terms(" · " + inputs[0].provider)}
          </p>
          <LayerCheckpoints input={inputs[0]} inViewer={inViewer} />
        </> : <>
          <InputMatrix inputs={inputs} />
          <LayerHint as="p" className="layer-viewer-state" label="In viewer" hint={viewerHint}>
            In viewer <StatusMark status={inViewer} pill />
          </LayerHint>
        </>}
      </div>}
      <MapHistory history={status.history} />
      {imports?.status?.ndviSeries?.[status.jobId]?.state !== "running" && <LayerUpdate update={status.update} />}
      <ProcessingGuide item={item} activeFrame={activeFrame} />
    </div>, document.body);
}

export function LayerList({ groups, selected, activeFrame, chooseLayer, references, updateReference, terrain, manifest, archiveId, wildfires }) {
  const controller = useContext(MapImports);
  const imports = controller.area === archiveId ? controller : null;
  const importStatus = imports?.connectionError ? null : imports?.status;
  const [detail, setDetail] = useState(null);
  const timer = useRef(null);
  const returnFocus = useRef(null);
  const suppressFocus = useRef(null);
  const id = useId();
  const showWildfires = Boolean(wildfires);
  const { itemsById, statuses } = useMemo(() => {
    const items = groups.flatMap(([, entries]) => entries);
    if (showWildfires) items.push({ ...wildfireLayer, kind: manifest.wildfires?.available ? "event" : undefined });
    return {
      itemsById: new Map(items.map((item) => [item.id, item])),
      statuses: new Map(items.map((item) => [item.id, item.id === "osm"
        ? osmStatus(terrain.status, terrain.error) : layerStatus(item, manifest, importStatus)])),
    };
  }, [groups, showWildfires, manifest, importStatus, terrain.status, terrain.error]);
  const openItem = detail && itemsById.get(detail.id);

  function keepOpen() {
    clearTimeout(timer.current);
  }

  function dismiss(restoreFocus = false) {
    keepOpen();
    const trigger = returnFocus.current;
    returnFocus.current = null;
    setDetail(null);
    if (restoreFocus && trigger?.isConnected) {
      suppressFocus.current = trigger;
      trigger.focus({ preventScroll: true });
      suppressFocus.current = null;
    }
  }

  function show(event, item, pinned = false) {
    // A touch focuses the pin before click. Opening now can cover it and swallow that tap.
    if (event.type === "focus" && !event.target.matches(":focus-visible")) return;
    if (!pinned && (event.pointerType === "touch" || detail?.pinned || suppressFocus.current === event.currentTarget)) return;
    keepOpen();
    const target = event.currentTarget;
    const trigger = target.closest(".status-layer-row") ?? target;
    const open = () => {
      returnFocus.current = pinned ? target : null;
      setDetail({ id: item.id, trigger, pinned, anchor: trigger.getBoundingClientRect() });
    };
    // A diagonal path to a button can cross several neighbouring rows.
    // Entering the card cancels the switch. Clicks and keyboard focus are immediate.
    if (!pinned && event.pointerType && detail && detail.id !== item.id) timer.current = setTimeout(open, 220);
    else open();
  }

  function hoverEvents(item) {
    return {
      onPointerEnter: (event) => show(event, item),
      onPointerMove: (event) => {
        if (detail && detail.id !== item.id && event.movementX > 0) show(event, item);
      },
      onPointerLeave: closeLater,
    };
  }

  function closeLater() {
    keepOpen();
    if (detail?.pinned) return;
    timer.current = setTimeout(() => {
      // Keyboard users can stay in the menu even after the pointer moves away.
      const card = document.getElementById(id);
      if (!card?.matches(":hover") && !card?.querySelector(":focus-visible")) setDetail(null);
    }, 500);
  }

  useEffect(() => {
    const escape = (event) => {
      if (event.key === "Escape") dismiss(true);
    };
    const dismissOutside = (event) => {
      const pin = returnFocus.current;
      if (!pin || event.target.closest?.(".layer-status-card, .term-definition") || pin.closest(".status-layer-row")?.contains(event.target)) return;
      dismiss();
    };
    const positionHelp = (event) => {
      if (event.target.closest?.(".layer-status-card, .term-definition")) return;
      setDetail((current) => {
        if (!current?.trigger.isConnected) return null;
        const anchor = current.trigger.getBoundingClientRect();
        const sidebar = current.trigger.closest(".sidebar")?.getBoundingClientRect();
        return sidebar && (anchor.bottom <= sidebar.top || anchor.top >= sidebar.bottom) ? null : { ...current, anchor };
      });
    };
    window.addEventListener("keydown", escape);
    window.addEventListener("scroll", positionHelp, true);
    window.addEventListener("resize", positionHelp);
    document.addEventListener("pointerdown", dismissOutside);
    return () => {
      clearTimeout(timer.current);
      window.removeEventListener("keydown", escape);
      window.removeEventListener("scroll", positionHelp, true);
      window.removeEventListener("resize", positionHelp);
      document.removeEventListener("pointerdown", dismissOutside);
    };
  }, []);

  function detailToggle(item) {
    const isOpen = detail?.id === item.id;
    const isPinned = isOpen && detail.pinned;
    return <button type="button" className="reference-details layer-detail-toggle" aria-label={"Pin " + item.title + " details"}
      title={isPinned ? "Unpin and close layer details" : "Pin layer details open"} aria-pressed={isPinned}
      aria-haspopup="dialog" aria-expanded={isOpen} aria-controls={isOpen ? id : undefined}
      onFocus={(event) => show(event, item)} onClick={(event) => {
        if (isPinned) dismiss();
        else show(event, item, true);
      }}>
      <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
        stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M7 3h10v2l-1.5 1v5l3.5 3.5V16H5v-1.5L8.5 11V6L7 5zM12 16v6" />
      </svg>
    </button>;
  }

  return <div className="layer-list">
    {wildfires && <div className="status-layer-row wildfire-status-row"
      {...hoverEvents(itemsById.get("wildfires"))}
      onFocus={(event) => show(event, itemsById.get("wildfires"))} onBlur={closeLater}>
      <div>
        {wildfires.controls}
        <p className="wildfire-status-summary">{terms(statuses.get("wildfires").sourceSummary)}
          <StatusMark status={statuses.get("wildfires").badge} pill />
        </p>
      </div>
      {detailToggle(itemsById.get("wildfires"))}
    </div>}
    {groups.map(([group, items]) => (
      <section key={group} className="layer-group">
        <h3>{group}</h3>
        {items.map((item) => {
          const status = statuses.get(item.id);
          const reference = references[item.id];
          const isSelected = reference ? reference.enabled : selected === item.id;
          const description = [status.sourceSummary, status.badge?.label, statusDate(status.history?.through) && "Saved through " + statusDate(status.history.through)]
            .filter(Boolean).join(". ");
          return <div key={item.id} className={"status-layer-row" + (reference ? " reference-layer" : "")}
            {...hoverEvents(item)}
            onBlur={(event) => {
              if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) closeLater();
            }}>
            <button type="button" className={"layer-button" + (isSelected ? " selected" : "")}
              role={reference ? "switch" : undefined} aria-checked={reference?.enabled}
              aria-pressed={!reference && item.kind ? isSelected : undefined} aria-disabled={!item.kind || undefined}
              aria-label={item.title} aria-description={description || undefined}
              onFocus={(event) => show(event, item)} onClick={(event) => {
                if (item.id === "osm" && !status.ready) show(event, item, true);
                else if (item.id === "osm" && !osmDetails.some(([key]) => reference[key])) {
                  updateReference("osm", { ...osmDefaults, enabled: true });
                } else if (reference) updateReference(item.id, { enabled: !reference.enabled });
                else if (item.kind) { dismiss(); chooseLayer(item.id); }
              }}>
              <LayerRowText item={item} status={status} />
              {reference && <span className="reference-switch" aria-hidden="true" />}
            </button>
            {detailToggle(item)}
          </div>;
        })}
      </section>
    ))}
    {openItem && <LayerGuide key={openItem.id} detail={detail} item={openItem} status={statuses.get(openItem.id)}
      id={id} activeFrame={selected === openItem.id ? activeFrame : null}
      active={openItem.id === "wildfires" ? wildfires?.active : references[openItem.id]?.enabled ?? (selected === openItem.id)}
      reference={references[openItem.id]} updateReference={updateReference} terrain={terrain} imports={imports}
      dismiss={dismiss} keepOpen={keepOpen} closeLater={closeLater} />}
  </div>;
}
