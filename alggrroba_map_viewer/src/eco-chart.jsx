import React, { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { api, historyCsv, monthlyId, number } from "./eco.js";
import { Icon } from "./eco-sidebar.jsx";

const measures = {
  ndvi: ["Greenness", "NDVI", "#90deb0"],
  matchedNDVI: ["Analysis area", "NDVI", "#90deb0"],
  control: ["Unburned", "NDVI", "#82cef8"],
  expected: ["Expected", "NDVI", "#efc689"],
  includingEstimates: ["With estimates", "NDVI", "#ceabf2"],
  coverage: ["Observed", "%", "#8bd5ee"],
  pairedCoverage: ["Paired", "%", "#d9d992"],
  recovery: ["Greenness recovery", "%", "#8de1ba"],
  rain: ["Rainfall", "mm", "#73c7ff"],
  canopy: ["Canopy model", "%", "#b4d977"],
  height: ["Height", "m", "#e7bb83"],
};
const metrics = {
  Greenness: ["ndvi", "control", "expected"],
  Recovery: ["recovery"],
  Canopy: ["canopy"],
  Height: ["height"],
  Rainfall: ["rain"],
  Coverage: ["coverage", "pairedCoverage"],
  "Gap sensitivity": ["ndvi", "includingEstimates"],
};
const labels = new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
const month = day => day && labels.format(new Date(day.slice(0, 7) + "-01"));
const has = (serie, key) => serie.some(row => Number.isFinite(row[key]));

// The storage date anchors a structural survey on the monthly time axis.
function evidencePeriod(key, date) {
  const year = date.slice(0, 4);
  if (key === "canopy") return year + " · annual";
  if (key === "height" && year === "2014") return "Dec 2014 – Jan 2015";
  if (key === "height" && year === "2020") return "Jul–Oct 2020";
  return month(date);
}

function Chart({ rows, keys, day, ignition, jump }) {
  const [hover, setHover] = useState(-1);
  const target = rows.findIndex(row => row.date.slice(0, 7) === day?.slice(0, 7));
  const index = rows[hover] ? hover : target >= 0 ? target : rows.length - 1;
  const item = rows[index];
  const colors = keys.map(key => measures[key][2]);
  const unit = measures[keys[0]][1];
  const last = Math.max(1, rows.length - 1);
  const x = i => 40 + 748 * i / last;
  const hoveredIndex = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    const cx = 800 * (event.clientX - rect.x) / rect.width;
    return Math.max(0, Math.min(last, Math.round((cx - 40) / 748 * last)));
  };
  if (!item) return null;
  const period = Number.isFinite(item[keys[0]]) ? evidencePeriod(keys[0], item.date) : month(item.date);
  const values = rows.flatMap(row => keys.map(k => row[k])).filter(Number.isFinite);
  const low = Math.min(0, ...values);
  const high = Math.max(unit === "%" ? 100 : 0.1, ...values);
  const y = v => 112 - (v - low) * 96 / (high - low);
  const fire = rows.findIndex(row => row.date.slice(0, 7) === ignition?.slice(0, 7));
  const baseline = keys.includes("recovery");
  return <div className="eco-chart">
    <div className="eco-line">
      <strong>{period}</strong>
      {keys.map((key, index) => <span key={key} style={{ color: colors[index] }}>
        {measures[key][0]} <b>{number(item[key], unit === "NDVI" ? 3 : 1)}</b> {unit}
      </span>)}
    </div>
    <svg viewBox="0 0 800 140" preserveAspectRatio="none" tabIndex={0} role="slider"
      aria-label="History. Select a month to view its landscape" aria-valuenow={index} aria-valuetext={period}
      aria-valuemin={0} aria-valuemax={rows.length - 1}
      onPointerMove={event => setHover(hoveredIndex(event))} onPointerLeave={() => setHover(-1)}
      onClick={event => jump(rows[hoveredIndex(event)]?.date)}
      onKeyDown={event => {
        if (event.key === "Enter") return jump(item.date);
        if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
        event.preventDefault();
        setHover(Math.max(0, Math.min(last, index + (event.key === "ArrowRight" ? 1 : -1))));
      }}>
      {[low, (low + high) / 2, high].map(v => <g key={v}>
        <line x1="40" x2="788" y1={y(v)} y2={y(v)} stroke="#38514c" strokeDasharray="3,4"/>
        <text x="34" y={y(v) + 4} textAnchor="end">{number(v, unit === "NDVI" ? 2 : 0)}</text>
      </g>)}
      {rows.map((row, i) => row.date.endsWith("-01") && Number(row.date.slice(0, 4)) % 2 === 0 &&
        <text key={i} x={x(i)} y="133" textAnchor="middle">{row.date.slice(0, 4)}</text>)}
      {baseline && <line x1="40" x2="788" y1={y(90)} y2={y(90)} stroke="#e1d592" strokeDasharray="5,4" />}
      {fire >= 0 && <g>
        <line x1={x(fire)} x2={x(fire)} y1="13" y2="114" stroke="#fb938a" strokeDasharray="4,2" />
        <text x={Math.min(700, x(fire) + 5)} y="12" style={{ fill: "#fdb0a8" }}>Fire · {month(ignition)}</text>
      </g>}
      {keys.map((key, i) => {
        const path = rows.map((row, n) => !Number.isFinite(row[key]) ? "" :
          (Number.isFinite(rows[n - 1]?.[key]) ? "L" : "M") + x(n) + "," + y(row[key])).join("");
        return <g key={key} fill={colors[i]}>
          {key === "rain" ? rows.map((row, n) => Number.isFinite(row[key]) &&
            <rect x={x(n) - 1} width={Math.max(1, 600 / last)} y={y(row[key])}
              height={y(0) - y(row[key])} rx="0.5" key={n}/>)
            : <path d={path} fill="none" stroke={colors[i]} strokeWidth="1.7" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />}
          {rows.map((row, n) => Number.isFinite(row[key]) && !Number.isFinite(rows[n - 1]?.[key]) &&
            !Number.isFinite(rows[n + 1]?.[key]) && <circle key={n} cx={x(n)} cy={y(row[key])} r="3" />)}
          {Number.isFinite(item[key]) && <circle cx={x(index)} cy={y(item[key])} r="4" stroke="#102020" />}
        </g>;
      })}
      <line x1={x(index)} x2={x(index)} y1="12" y2="115" stroke="#dbeae7" opacity=".8"/>
    </svg>
  </div>;
}

function Summary({ study, rows, day, isFire }) {
  const results = ["ndvi", "rain", "canopy", "height"].map(key => {
    const latest = rows.findLast(row => row.date.slice(0, 7) <= day.slice(0, 7) && Number.isFinite(row[key]));
    return <div className="eco-metric" key={key}>
      <small>{measures[key][0]}</small>
      <strong>{number(latest?.[key])} {latest && measures[key][1] !== "NDVI" ? measures[key][1] : ""}</strong>
      <small>{latest ? evidencePeriod(key, latest.date) : "Unavailable"}</small>
    </div>;
  });
  return <div className="eco-summary">
    <strong>Latest evidence through {month(day)}</strong>
    <div className="eco-metric-grid">{results}</div>
    {isFire && <>
      <p>{number(study.matchedCells, 0)} of {number(study.cells, 0)} burned cells matched · {number(study.controlCells, 0)} reference cells</p>
      {study.pilot && <p>Two successive years at ≥90% of expected greenness · <b>{study.recoveredYear ?? "Unconfirmed"}</b></p>}
      <p>Greenness compares the analysis area with its baseline. The cards and Gap sensitivity use the full mapped area. Check paired coverage before interpreting recovery.</p>
      <p>Greenness alone cannot confirm tree recovery. Use dated height and crown cover for structure.</p>
    </>}
    {study.notes?.map((message, index) => <p className="eco-caution" key={index}>{message}</p>)}
  </div>;
}

export function Inspector({ panel, point, notes, fire, selection, setSelection, eventId, selectEvent, player,
  manifest, currentDate, chooseLayer, token, prepare }) {
  const [metric, setMetric] = useState("Greenness");
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const isFire = selection.startsWith("fire:");
  const feature = isFire ? fire.features.find(item => item.id === eventId)
    : notes.find(item => "note:" + item.id === selection);
  const geometry = useMemo(() => selection === "pixel" && point
    ? { type: "Point", coordinates: [point.lng, point.lat] } : feature?.geometry,
    [point, selection, feature]);
  const study = isFire ? manifest.eco?.fires?.[eventId] : null;
  const data = isFire ? study : result?.geometry === geometry ? result?.data : null;
  const rows = data?.series ?? [];
  const year = (currentDate || manifest.end).slice(0, 4);
  const yearData = data?.years?.find(item => String(item.year) === year)?.values;
  const options = Object.keys(metrics).filter(name => has(rows, metrics[name].at(-1)) || (name !== "Gap sensitivity" && has(rows, metrics[name][0])));
  const active = options.includes(metric) ? metric : options[0];
  const availableKeys = metrics[active]?.filter(key => has(rows, key)).map(key =>
    key === "ndvi" && active === "Greenness" && isFire && has(rows, "matchedNDVI") ? "matchedNDVI" : key);
  function downloadHistory() {
    const file = new Blob([historyCsv(rows)], { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    link.download = "andarax-" + selection.replace(/[^a-z0-9-]+/gi, "-") + "-history.csv";
    link.href = URL.createObjectURL(file);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
  const pane = useRef(null);
  useEffect(() => {
    setError("");
    if (!geometry || isFire || !token) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api("inspect", { geometry }, token, controller.signal).then(data => {
        if (!controller.signal.aborted) setResult({ geometry, data });
      }).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    }, 140);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [geometry, token, retry, isFire]);

  useEffect(() => {
    if (selection !== "pixel" || !point || !player) return;
    const element = document.createElement("div");
    element.className = "eco-probe";
    const marker = new maplibregl.Marker({ element }).setLngLat([point.lng, point.lat]).addTo(player.map);
    return () => marker.remove();
  }, [selection, point, player]);

  function jump(date) {
    if (date && manifest.layers.some(l => l.id === monthlyId)) chooseLayer(monthlyId, date.slice(0, 7) + "-15");
  }

  return <section className="eco-inspector" ref={pane}>
    <div>
      <div className="eco-line">
        <select aria-label="Analyze location" value={selection} onChange={event => {
          const id = event.target.value;
          if (id.startsWith("fire:")) selectEvent(id.slice(5));
          else setSelection(id);
        }}>
          <option value="">Click a pixel or select an area…</option>
          {point && <option value="pixel">Pixel · {point.lat.toFixed(5)}, {point.lng.toFixed(5)}</option>}
          {notes.length > 0 && <optgroup label="Map notes">{notes.map(item =>
            <option key={item.id} value={"note:" + item.id}>{item.properties.name}</option>)}</optgroup>}
          <optgroup label="Wildfire perimeters">{fire.features.slice().reverse().map(({ id, properties }) =>
            <option key={id} value={"fire:" + id}>{properties.start || properties.visibleFrom} · {properties.name}</option>)}</optgroup>
        </select>
        {geometry && <button aria-label="Locate analysis area" title="Locate analysis area"
          onClick={() => player?.locateFeature({ geometry })}><Icon name="locate" /></button>}
        {active && <select aria-label="Chart metric" value={active} onChange={event => setMetric(event.target.value)}>
          {options.map(name => <option key={name}>{name}</option>)}
        </select>}
        {rows.length > 0 && <button onClick={downloadHistory} aria-label="Download history as CSV"
          title="Save the full monthly history. Missing measurements remain blank.">CSV ↓</button>}
      </div>
      {error ? <p className="eco-caution" role="alert">{error} <button onClick={() => setRetry(retry + 1)}>Retry</button></p>
        : !selection || (!geometry && !study) ? <p className="eco-empty">Select a point on the map or choose a saved region or fire to see its history.</p>
        : isFire && !study ? <p>Fire history is unavailable. <button onClick={() => prepare("dynamics")}>Prepare histories</button></p>
        : !data ? <p role="status">Reading observations…</p>
        : panel === "indicators" ? <>
          {isFire ? <p>For area indicators, select a pixel or a saved region. Fire records are summarized in Overview.</p>
            : yearData ? <div className="eco-values">{Object.entries(yearData).map(([id, value]) => {
              const item = manifest.layers.find(l => l.id === id);
              return <button key={id} disabled={!item} onClick={() => chooseLayer(id, year + "-12-31")}>
                <span>{item?.title || id}</span><b>{number(value, 3)}</b></button>;
            })}</div> : <p>No annual observations in {year}. Try a completed year with broader coverage.</p>}
        </> : availableKeys?.length ? <>
          <Chart rows={rows} keys={availableKeys} day={currentDate} ignition={study?.start} jump={jump} />
          <small>{active === "Recovery" ? "Dashed line at 90%. The fire month is excluded. " : ""}
            Select a month to see the landscape. Gaps indicate missing evidence.</small>
        </> : <p>No supported observations for this selection.</p>}
    </div>
    {data && <Summary study={data} day={currentDate || manifest.end} rows={rows} isFire={isFire} />}
  </section>;
}
