import React, { useEffect, useMemo, useRef, useState } from "react";
import { restricted } from "./landscape.js";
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

function Chart({ rows, keys, day, ignition, jump, comparing }) {
  const labels = comparing ? {
    north: ["North-facing", measures[comparing][1], "#87ceff"],
    south: ["South-facing", measures[comparing][1], "#ffc180"],
  } : measures;
  const [hover, setHover] = useState(-1);
  const target = rows.findIndex(row => row.date.slice(0, 7) === day?.slice(0, 7));
  const index = rows[hover] ? hover : target >= 0 ? target : rows.length - 1;
  const item = rows[index];
  const colors = keys.map(key => labels[key][2]);
  const unit = labels[keys[0]][1];
  const last = Math.max(1, rows.length - 1);
  const x = i => 40 + 748 * i / last;
  const hoveredIndex = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    const cx = 800 * (event.clientX - rect.x) / rect.width;
    return Math.max(0, Math.min(last, Math.round((cx - 40) / 748 * last)));
  };
  if (!item) return null;
  const period = keys.some(k => Number.isFinite(item[k])) ? evidencePeriod(comparing || keys[0], item.date) : month(item.date);
  const values = rows.flatMap(row => keys.map(k => row[k])).filter(Number.isFinite);
  const low = Math.min(0, ...values);
  const high = Math.max(unit === "%" ? 100 : 0.1, ...values);
  const y = v => 112 - (v - low) * 96 / (high - low);
  const fire = rows.findIndex(row => row.date.slice(0, 7) === ignition?.slice(0, 7));
  const baseline = comparing === "recovery" || keys.includes("recovery");
  return <div className="eco-chart">
    <div className="eco-line">
      <strong>{period}</strong>
      {keys.map((key, index) => <span key={key} style={{ color: colors[index] }}>
        {labels[key][0]} <b>{number(item[key], unit === "NDVI" ? 3 : 1)}</b> {unit}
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
    {study.totalCells != null && <p>{number(study.cells,0)} of {number(study.totalCells,0)} cells included
      {study.terrain && " · " + number(study.terrain.elevation,0) + " m · " + number(study.terrain.slope,1) + "° mean slope"}</p>}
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

function TerrainSummary({comparison, field, day}) {
  const title = measures[field]?.[0];
  return <div>
    <div className="terrain-summary">{["north","south"].map(side => {
      const area = comparison[side];
      const row = area.series.findLast(r => r.date.slice(0,7) <= day.slice(0,7) && Number.isFinite(r[field]));
      return <div key={side}>
        <strong>{side==="north"?"North":"South"}-facing</strong>
        <small>{number(area.cells,0)} cells · {number(area.cells * .09,1)} ha</small>
        {area.terrain && <small>{number(area.terrain.elevation,0)} m · {number(area.terrain.slope,1)}° mean slope</small>}
        <b>{row ? number(row[field],3)+" "+measures[field][1] : "No data"}</b>
        <small>{row && evidencePeriod(field,row.date)} · {title}</small>
        {area.pilot && <small>Recovery · {area.recoveredYear ?? "Unconfirmed"}</small>}
      </div>;
    })}</div>
    <p>NW, N, NE versus SW, S, SE. East, west and flat ground are excluded. Compare elevation and coverage as well as aspect.</p>
    {field === "rain" && <p className="eco-caution">Nearby slopes can share one rainfall cell. The native grid is about 2.5 km across.</p>}
  </div>;
}

export function Inspector({ panel, notes, fire, selection, setSelection, selectEvent, player,
  manifest, currentDate, chooseLayer, token, prepare, terrainFilter, terrainCompare }) {
  const [metric, setMetric] = useState("Greenness");
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const isFire = selection.startsWith("fire:");
  const eventId = isFire ? selection.slice(5) : null;
  const feature = isFire ? fire.features.find(item => item.id === eventId)
    : notes.find(item => "note:" + item.id === selection);
  const geometry = feature?.geometry;
  const study = isFire ? manifest.eco?.fires?.[eventId] : null;
  const filtered = restricted(terrainFilter);
  const usePrepared = isFire && !filtered && !terrainCompare;
  const input = isFire ? study && {fireId:eventId} : selection==="region" ? {whole:true} : geometry && {geometry};
  const query = !usePrepared && input && JSON.stringify({
    ...input, ...(filtered && {terrain:terrainFilter}), ...(terrainCompare && {compare:true}),
  });
  const data = usePrepared ? study : query && result?.query === query ? result.data : null;
  const rows = data?.series ?? [];
  const comparison = data?.comparison;
  const year = (currentDate || manifest.end).slice(0, 4);
  const annual = a => a?.years?.find(item => String(item.year) === year)?.values;
  const yearData = annual(data);
  const options = Object.keys(metrics).filter(name => name === "Gap sensitivity"
    ? !comparison && has(rows, "includingEstimates")
    : metrics[name].some(key => has(rows, key)));
  const active = options.includes(metric) ? metric : options[0];
  const availableKeys = metrics[active]?.filter(key => has(rows, key)).map(key =>
    key === "ndvi" && active === "Greenness" && isFire && has(rows, "matchedNDVI") ? "matchedNDVI" : key);
  const field = active === "Gap sensitivity" ? "includingEstimates" : availableKeys?.[0];
  const compareRows = useMemo(() => {
    if (!comparison) return null;
    const series = side => new Map(comparison[side].series.map(r => [r.date, r[field]]));
    const n=series("north"), s=series("south");
    return rows.map(({date}) => ({date,north:n.get(date),south:s.get(date)}));
  }, [rows,comparison,field]);
  function downloadHistory() {
    const subsets = comparison ? Object.entries(comparison) : [["Selected", data]];
    const csv = subsets.flatMap(([label, subset], i) => historyCsv(subset.series).trim().split("\r\n")
      .map((row, j) => j === 0 ? (i === 0 ? "terrain_group,"+row : null) : label+","+row)).filter(Boolean);
    const file = new Blob([csv.join("\r\n")+"\r\n"], { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    const scope = comparison ? "north-south" : filtered ? "filtered" : "all";
    link.download = "andarax-" + selection.replace(/[^a-z0-9-]+/gi, "-") + "-"+scope+"-history.csv";
    link.href = URL.createObjectURL(file);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
  const pane = useRef(null);
  useEffect(() => {
    setError("");
    if (!query || !token) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api("inspect", JSON.parse(query), token, controller.signal).then(data => {
        if (!controller.signal.aborted) setResult({ query, data });
      }).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    }, 140);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [query, token, retry]);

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
          <option value="">Choose a saved location or area…</option>
          <option value="region">Entire study area</option>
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
        : !selection || (!input && !isFire) ? <p className="eco-empty">Choose the entire study area, a saved marker, a region or a fire. Use Inspect on the map for a temporary reading.</p>
        : isFire && !study ? <p>Fire history is unavailable. <button onClick={() => prepare("dynamics")}>Prepare histories</button></p>
        : !data ? <p role="status">Reading observations{terrainCompare ? " for both slopes" : ""}… A new regional selection can take a minute.</p>
        : data.cells === 0 ? <p>No cells match these terrain filters. Widen the ranges or reset the filters.</p>
        : panel === "indicators" ? <>
          {isFire && !yearData ? <p>Choose Overview for fire history. Area indicators are available for saved markers and regions.</p>
            : yearData ? <div className="eco-values">{Object.entries(yearData).map(([id, value]) => {
              const item = manifest.layers.find(l => l.id === id);
              return <button key={id} disabled={!item} onClick={() => chooseLayer(id, year + "-12-31")}>
                <span>{item?.title || id}</span><b>{comparison ?
                  "N "+number(annual(comparison.north)?.[id],3)+" · S "+number(annual(comparison.south)?.[id],3) : number(value, 3)}</b></button>;
            })}</div> : <p>No annual observations in {year}. Try a completed year with broader coverage.</p>}
        </> : availableKeys?.length ? <>
          <Chart rows={compareRows || rows} keys={comparison ? ["north","south"] : availableKeys}
            comparing={comparison && field} day={currentDate} ignition={study?.start} jump={jump} />
          <small>{active === "Recovery" ? "Dashed line at 90%. The fire month is excluded. " : ""}
            Select a month to see the landscape. Gaps indicate missing evidence.</small>
        </> : <p>No supported observations for this selection.</p>}
    </div>
    {comparison ? <TerrainSummary comparison={comparison} field={field} day={currentDate || manifest.end} />
      : data && <Summary study={data} day={currentDate || manifest.end} rows={rows} isFire={isFire} />}
  </section>;
}
