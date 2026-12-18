import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, number } from "./eco.js";
import { ProfileLocation } from "./analysis-location.jsx";
import { LayerHint } from "./layer-hint.jsx";
import { terms } from "./terms.jsx";
import { FogTimeline } from "./fog-timeline.jsx";
import "./fog-profile.css";

const months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
const compass = "N NE E SE S SW W NW".split(" ");
const kinds = ["radiation", "advection", "orographic"];
const labels = { all: "All mechanisms", radiation: "Radiation", advection: "Advection", orographic: "Orographic" };
const colours = ["#c2a3ff", "#78c6ff", "#67e4b7"];
const clock = h => Number.isFinite(h) ? String(h).padStart(2, "0") + ":00" : "—";
const fmt = (n, unit, digits = 1) => {
  if (!Number.isFinite(n)) return "—";
  if (unit === "%" && n > 0 && n < 10**-digits) return "<" + number(10**-digits,digits) + unit;
  return number(n, digits) + unit;
};
const total = values => Number.isFinite(values[0]) ? values.reduce((a,b) => a+b, 0) : null;
const mark = (i) => i ? "B" : "A";
const summerIncluded = (year, first, last) => first <= year + "-06-01" && last >= year + "-08-31";
const overlap = "If several rules fit, the combined view counts the hour once. Upslope flow takes priority, then advection, then radiation. Individual layers retain overlaps.";
const metrics = local => [
  ["Favourable", "Hours that meet the model rules across the entire date range. An hour can qualify even if nobody saw fog.", p => fmt(p.hours, " h")],
  ["Frequency", "The share of hours with enough weather data that meet the selected rules. Missing hours stay out of the denominator.", p => fmt(100 * p.hours / p.validHours, "%", 2)],
  ["Summer", "Favourable hours in June, July and August within the selected dates. See Years & ecology to compare summers.", p => fmt(p.summerHours, " h")],
  ["Days", (local ? "Madrid" : "UTC") + " calendar days with at least one favourable hour. A short spell across midnight can count on two days.", p => number(p.days)],
  ["Main driver", "The mechanism with the most favourable hours. " + overlap, p => labels[p.dominant] ?? "—"],
  ["Wind from", "The most common direction the wind came from during favourable hours. Winds below 0.5 m/s count as calm.", p => p.wind ?? "—"],
  ["Peak month", "Month with the highest percentage of favourable hours. The earliest month wins a tie.", p => months[p.month - 1] ?? "—"],
  [local ? "Peak Madrid" : "Peak UTC", "Hour with the highest favourable percentage. " + (local ? "Madrid time includes daylight saving." : "Add one hour for mainland Spain in winter or two during daylight saving time."), p => clock(p.hour)],
  ["Mean spell", "Average length of an unbroken run of favourable hours. Gaps and the ends of the selected period cut runs short.", p => fmt(p.duration, " h")],
];
const views = {
  monthly: ["Months", "Which months stand out?", "Bars count favourable hours across years. Longer months have more chances. Month × hour shows percentages."],
  daily: ["Hours", "When is the air most favourable?", "Each bar shows the percentage of usable observations at that hour that meet the rules. A peak near dawn can suggest overnight cooling."],
  heat: ["Month × hour", "Does the daily rhythm shift?", "Each cell compares the same hour across usable days in one month. Follow a bright band from winter to summer to see how its timing changes."],
  rose: ["Wind rose", "Where does the air come from?", "A longer spoke means more favourable hours with wind from that direction. This describes winds during favourable hours. Frequent winds can dominate even if they rarely bring fog."],
  years: ["Years & ecology", "Could low cloud help a slope stay green?", "Compare similar sites in a dry summer. Is the slope with more upslope hours greener? Leaves may catch droplets. Soil or irrigation can also explain a difference."],
};

// A changed point or period immediately invalidates its old readout. The two
// points and their optional vegetation queries can finish independently.
function useFogData(path, point, {first, last, mechanism, token, source = "cerra", region = "", regions = [], revision}) {
  const [response, setResponse] = useState({});
  const [attempt, setAttempt] = useState(0);
  const plan = path === "fog-plan";
  const body = point && JSON.stringify(plan ? {kind:"history", type:mechanism, region:point.roiId}
    : {lon:point.lon, lat:point.lat, roiId:point.roiId, source, region, first, last, type:mechanism});
  // Edits can change the polygon without changing its id. Only send the id to the viewer.
  const area = source === "cerra" && regions.find(r => r.id === (point?.roiId || region));
  const request = body && JSON.stringify([body, area?.geometry, revision]);
  useEffect(() => {
    if (!request || !token) return;
    const controller = new AbortController();
    const update = result => {
      if (!controller.signal.aborted) setResponse({ request, attempt, ...result });
    };
    let timer;
    const read = () => api(path, JSON.parse(body), token, controller.signal).then(data => {
      update({data});
      if (plan && data.job?.state === "running" && data.job.scope === data.scope && !controller.signal.aborted) {
        timer = setTimeout(read, 2500);
      }
    }).catch(error => update({error: error.message}));
    read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [path, body, request, token, attempt, plan]);
  if (!request) return {};
  if (!token || response.request !== request || response.attempt !== attempt) return {loading: true};
  return {...response, retry: () => setAttempt(n => n + 1)};
}

// A comparison region may have fewer published months than the map.
// Check that region locally before requesting a pair of aligned histories.
function useComparisonHistory(point, controls) {
  const check = controls.source === "cerra" && point?.roiId && point.roiId !== controls.region &&
    controls.regions.some(r => r.id === point.roiId);
  const result = useFogData("fog-plan", check && point, controls);
  if (!check) return {};
  const history = result.data?.history;
  if (result.loading) return {loading:true};
  if (!history?.ready || history.last < controls.first || history.first > controls.last) {
    return {error:result.error || "Choose this region in CERRA history and calculate the selected dates first.", retry:result.retry};
  }
  return {history};
}

function useSite(i, controls, ecology, selection) {
  const {points, first, last, source, regions = []} = controls;
  const point = points[i];
  const roi = point?.roiId && regions.find(r => r.id === point.roiId);
  const unsupported = point?.roiId && (source !== "cerra" || !roi);
  const profile = useFogData("fog-profile", !unsupported && !selection.error && !controls.checking && point,
    selection.history ? {...controls, revision:selection.history.revision} : controls);
  const include = ecology && profile.data?.years.some(r => summerIncluded(r.year,first,last));
  const summer = useFogData("fog-ecology", include && point, controls);
  return {i, point, roi, ...profile, ...selection, summer};
}

function SitePicker({site, controls}) {
  const {probes = [], regions = [], source, setPoints, activeSlot, setActiveSlot} = controls;
  const {i, point, data, roi} = site;
  const local = source === "cerra";
  const saved = local ? regions : [];
  const selected = !point ? "" : point.roiId ? local && roi ? "roi-" + point.roiId : -1 :
    point.probeId ? "probe-" + point.probeId : -1;
  const coords = point?.roiId ? "ROI · " + (roi?.properties.name || point.name) :
    point && [point.lat, point.lon].map(n => number(n,5)).join(", ");
  return <div className="fp-site" data-slot={i}>
    <button type="button" aria-pressed={i === activeSlot} onClick={() => setActiveSlot(i)}
      title={"Use the next map click for location " + mark(i)}>Place {mark(i)}</button>
    <select aria-label={"Fog profile location " + mark(i)} title={coords || "Choose a location"}
      value={selected} onChange={event => {
        const pick = event.target.value;
        const area = saved.find(r => "roi-" + r.id === pick);
        const probe = probes.find(p => "probe-" + p.probeId === pick);
        const next = area ? {roiId:area.id, name:area.properties.name} : probe ? {probeId:probe.probeId} : null;
        setPoints(previous => previous.map((p,j) => i === j ? next : p));
      }}>
      <option value="">{point ? "Clear location " + mark(i) : local ? "Map, probe or ROI" : "Map or saved probe"}</option>
      {selected === -1 && <option value={-1}>{point.roiId ? coords : point.name || coords}</option>}
      {!!probes.length && <optgroup label="Saved probes">{probes.map(p =>
        <option key={p.probeId} value={"probe-" + p.probeId}>Probe · {p.name}</option>)}</optgroup>}
      {!!saved.length && <optgroup label="Saved regions">{saved.map(r =>
        <option key={r.id} value={"roi-" + r.id}>ROI · {r.properties.name}</option>)}</optgroup>}
    </select>
    {point?.roiId && selected === -1 && <small className="eco-caution">{local ? "Region unavailable" : "ROI requires CERRA"}</small>}
    <ProfileLocation link={controls.locationLink} index={i} label={"fog profile "+mark(i)}/>
    {site.loading && <small role="status">Reading hourly data…</small>}
    {data && <small title={coords + (roi ? " · Regional terrain summary" : " · Mean elevation, slope and downhill direction of the terrain cell")}>
      {fmt(data.height," m",0)} · {fmt(data.slope,"°",0)} {data.slope >= .5 && Number.isFinite(data.aspect) ? compass[Math.round(data.aspect / 45) % 8] : ""}
    </small>}
  </div>;
}

function Summary({sites, local}) {
  const [expanded, setExpanded] = useState(false);
  return <>
    <button className="fp-expand" type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? "▾" : "▸"} Timing summary
      {sites.map(({i,data}) => <strong data-slot={i} key={i}>{mark(i)} · {fmt(data.hours," h")}</strong>)}
    </button>
    <div className="fp-summary" data-expanded={expanded}>
      {metrics(local).map(([title,hint,format]) => <LayerHint key={title} hint={hint} label={title}>
        <small>{title}</small>
        {sites.map(({i,data}) => <strong key={i} data-slot={i}>{mark(i)} · {data.validHours ? format(data) : "—"}</strong>)}
      </LayerHint>)}
    </div>
  </>;
}

function Failure({site}) {
  return <span className="eco-caution" role="alert">{site.error} <button type="button" onClick={site.retry}>Retry</button></span>;
}

function YearTable({sites, first, last}) {
  return <div className="fp-years">
    {!sites[0].data.years.some(r => summerIncluded(r.year,first,last)) &&
      <p className="eco-caution">Include 1 June to 31 August of at least one year to compare vegetation and rain.</p>}
    <div><table>
      <thead><tr><th>Year</th><th>Usable h</th><th>Fav. h</th><th>Summer h</th><th>Upslope h</th>
        <th>Rain mm</th><th>{terms("NDVI")}</th><th>{terms("NDMI")}</th></tr></thead>
      <tbody>{sites[0].data.years.map(({year}) => sites.map(({i,data,summer}) => {
        const row = data.years.find(r => r.year === year);
        if (!row) return null;
        const full = summerIncluded(year,first,last);
        const observations = full && summer.data?.years.find(r => r.year === year);
        return <tr data-slot={i} key={year + "-" + i}>
          <th>{mark(i)} · {year}</th><td data-label="Usable h">{number(row.validHours)}</td>
          <td data-label="Fav. h">{row.validHours ? number(row.hours) : "—"}</td>
          <td data-label="Summer h">{row.validHours ? number(row.summerHours) : "—"}</td>
          <td data-label="Upslope h">{full ? number(row.orographicSummerHours) : "—"}</td>
          <td data-label="Rain mm">{number(observations?.rain,1)}</td>
          <td data-label="NDVI">{number(observations?.ndvi,3)}</td>
          <td data-label="NDMI">{number(observations?.ndmi,3)}</td>
        </tr>;
      }))}</tbody>
    </table></div>
    {sites.map(({i,summer}) => summer.loading ? <small key={i} role="status">{mark(i)} · Reading summer records… </small>
      : summer.error ? <Failure key={i} site={summer}/> : null)}
    {sites.map(({i,summer}) => summer.data?.years.some(r=>r.coverage) && <details key={i}>
      <summary>{mark(i)} · Summer area coverage</summary>
      <p>Minimum coverage across the three months. Partial observations can describe a different part of the region each year.</p>
      {summer.data.years.map(r=><div key={r.year}>{r.year} · Rain {fmt(r.coverage.rain,"%")} · NDVI {fmt(r.coverage.ndvi,"%")} · NDMI {fmt(r.coverage.ndmi,"%")}</div>)}
    </details>)}
  </div>;
}

function valuesFor(data, view) {
  if (view === "monthly") return data.monthly.map(total);
  if (view === "heat") return data.heat.flat();
  return data[view];
}

function scaleFor(sites, view) {
  const max = Math.max(0, ...sites.flatMap(({data}) => valuesFor(data, view)).filter(Number.isFinite));
  if (!max) return 1;
  const order = 10 ** Math.floor(Math.log10(max));
  if (view === "rose") return Math.ceil(max * 2 / order) * order / 2;
  return order * [1, 2, 5, 10].find(step => step * order >= max);
}

function reading(data, view, index, zone) {
  if (!data.validHours) return "No usable weather in this period";
  if (view === "monthly") {
    const stack = data.monthly[index];
    return months[index] + " · " + fmt(total(stack), " h") +
      stack.map((value,i) => value > 0 ? " · " + labels[kinds[i]] + " " + number(value) : "").join("");
  }
  if (view === "rose") return compass[index] + " · " + fmt(data.rose[index]," h") + " · Calm " + fmt(data.calm," h");
  if (view === "daily") return clock(index) + " " + zone + " · " + fmt(data.daily[index],"%",2);
  const month = Math.floor(index / 24), hour = index % 24;
  return months[month] + " " + clock(hour) + " " + zone + " · " + fmt(data.heat[month][hour],"%",2);
}

function WindRose({data, width, height, index, max}) {
  const r = Math.min(width,height) / 2 - 18;
  return <g transform={"translate(" + width/2 + " " + height/2 + ")"}>
    {[.5, 1].map(f => <circle key={f} r={r*f} className="fp-rule"/>)}
    {compass.map((direction,i) => {
      const bearing = i*Math.PI/4;
      const x = Math.sin(bearing), y = -Math.cos(bearing);
      const length = r * data.rose[i] / max;
      const tip = angle => length * Math.sin(angle) + " " + -length * Math.cos(angle);
      return <g key={direction}>
        <line x2={x*r} y2={y*r} className="fp-rule"/>
        {length > 0 && <path d={"M0 0 L" + tip(bearing-.32) + " A" + length + " " + length + " 0 0 1 " + tip(bearing+.32) + " Z"}
          fill="var(--fp-site)" fillOpacity={i === index ? 1 : .65} stroke="var(--fp-site)"/>}
        <text x={x*(r+12)} y={y*(r+12)+4} textAnchor="middle" className={i === index ? "fp-active" : ""}>{direction}</text>
      </g>;
    })}
    <circle r={2.5} fill="#f3fdfa"/>
    <text x={8-width/2} y={14-height/2}>{fmt(max, " h")} ring</text>
  </g>;
}

function FogPlot({site: {data,i}, view, max, index, select, zone}) {
  const svg = useRef(null);
  const [size, setSize] = useState({width:400, height:160});
  useLayoutEffect(() => {
    const resize = new ResizeObserver(([entry]) => setSize(entry.contentRect));
    resize.observe(svg.current);
    return () => resize.disconnect();
  }, []);
  const width = Math.max(125,size.width), height = Math.max(120,size.height);
  const heat = view === "heat", rose = view === "rose", monthly = view === "monthly";
  const cols = rose ? 8 : monthly ? 12 : 24;
  const left = 44, top = 9, bottom = height-21, range = bottom-top;
  const step = (width-left-6)/cols, row = range/12;
  const values = valuesFor(data, view);
  const count = values.length;
  const read = reading(data, view, index, zone);
  function point(event) {
    const rect = svg.current.getBoundingClientRect();
    const x = event.clientX - rect.left, y = event.clientY - rect.top;
    if (rose) return select((Math.round(Math.atan2(x-width/2,height/2-y)*4/Math.PI) + 8) % 8);
    const col = Math.min(cols-1,Math.max(0,Math.floor((x-left)/step)));
    const line = Math.min(11,Math.max(0,Math.floor((y-top)/row)));
    select(heat ? line * cols + col : col);
  }
  function keyboard(event) {
    const move = {ArrowRight: 1, ArrowLeft: -1, ArrowUp: heat ? -24 : 1, ArrowDown: heat ? 24 : -1,
      Home: -count, End: count}[event.key];
    if (move == null) return;
    event.preventDefault();
    select(Math.min(count-1, Math.max(0, index+move)));
  }
  const ticks = monthly ? step > 23 ? 1 : 2 : step > 17 ? 2 : 4;
  return <div className="fp-plot" data-slot={i}>
    <strong>{mark(i)} · {read}</strong>
    <svg ref={svg} tabIndex={0} role="slider" aria-label={views[view][0] + " at " + mark(i)}
      aria-valuemin={0} aria-valuemax={count-1} aria-valuenow={index} aria-valuetext={read}
      onPointerMove={point} onPointerDown={point} onKeyDown={keyboard}>
      {rose ? <WindRose {...{data,width,height,index,max}}/> : <>
        {heat ? months.map((label,j) => (row >= 11 || j%2 === 0) &&
          <text key={label} x={left-6} y={top+row*(j+.5)+3} textAnchor="end">{label}</text>) :
          [0,.5,1].map(f => <g key={f}>
            <line x1={left} x2={width-6} y1={bottom-f*range} y2={bottom-f*range} className="fp-rule"/>
            <text x={left-4} y={bottom-f*range+3} textAnchor="end">{fmt(f*max, monthly ? " h" : "%", 2)}</text>
          </g>)}
        {values.map((value,j) => {
          const x = left + j%cols*step;
          const y = heat ? top + row*Math.floor(j/cols) : top;
          const h = heat ? row : range;
          if (!Number.isFinite(value)) return <path key={j} stroke={j===index ? "white" : "#64847b"}
            d={"M"+(x+.5)+","+(y+h-1)+"l"+(step-1)+","+ -Math.min(6,h-2)}/>;
          if (heat) return <rect key={j} x={x} y={y} width={step-.5} height={h-.5}
            fill={value > 0 ? "#70e5ce" : "#2b423d"} fillOpacity={value > 0 ? .2+.8*value/max : 1}
            stroke={j === index ? "white" : "none"}/>;
          const portions = monthly ? data.monthly[j] : [value];
          let high = bottom;
          return <g key={j} opacity={j === index ? 1 : .78}>
            {j === index && <rect x={x} y={top} width={step} height={range} fill="#ffffff1c"/>}
            {portions.map((portion,k) => {
              const length = range * portion/max;
              high -= length;
              return <rect key={k} x={x+step*.12} y={high} width={step*.76} height={length}
                fill={monthly ? colours[k] : "var(--fp-site)"}/>;
            })}
          </g>;
        })}
        {values.slice(0,cols).map((_,j) => j%ticks === 0 &&
          <text key={j} x={left+(j+.5)*step} y={height-5} textAnchor="middle" className={j === index%cols ? "fp-active" : ""}>
            {monthly ? months[j] : String(j).padStart(2,"0")}
          </text>)}
      </>}
    </svg>
  </div>;
}

function ChartPanel({sites, view, mechanism, first, last, zone}) {
  const initial = sites[0].data;
  const [index, select] = useState(() => {
    if (view === "years") return 0;
    if (view === "monthly" && initial.month) return initial.month-1;
    const series = valuesFor(initial,view);
    return Math.max(0,series.indexOf(Math.max(...series.filter(Number.isFinite))));
  });
  const years = view === "years";
  const max = years ? null : scaleFor(sites,view);
  return <div className="fp-body" data-pair={sites.length === 2} data-years={years}>
    {years ? <YearTable {...{sites,first,last}}/> : sites.map(site =>
      <FogPlot key={site.i} {...{site,view,max,index,select,zone}}/>)}
    <div className="fp-guide">
      <strong>{views[view][1]}</strong>
      <p>{views[view][2]}</p>
      {view === "monthly" && <>
        <div className="fp-key">{kinds.map((kind,k) => (mechanism === "all" || kind === mechanism) &&
          <span key={kind} style={{color:colours[k]}}>● {labels[kind]}</span>)}</div>
        <small>{mechanism === "all" ? overlap : "This layer counts every hour that fits this mechanism, including overlaps."}</small>
      </>}
      {view === "rose" && <small>Wind below 0.5 m/s counts as calm and has no direction.</small>}
      {view === "heat" && <div className="fp-key">0% <i/> {fmt(max,"%")} · / no data</div>}
      {years ? <>
        <small>First three counts follow your selection. Last four columns cover June–August. Compare orographic hours, rain total and means for greenness and moisture. A dash means unavailable.</small>
        <small>Each month weighs equally. Greenness can include gap filling and moisture may rely on few images. Fog hours cannot measure water caught.</small>
      </>
        : <small>Hover, tap or use arrow keys to inspect {sites.length === 2 ? "both sites" : "a value"}.</small>}
    </div>
  </div>;
}

export function FogProfile(props) {
  const [comparison,setComparison] = useState(false);
  const legacy = props.source !== "cerra";
  return <div className="fog-profile">
    {!legacy && <div className="fp-switch" role="group" aria-label="Fog analysis">
      <button type="button" aria-pressed={!comparison} onClick={()=>setComparison(false)}>Fog timeline</button>
      <button type="button" aria-pressed={comparison} onClick={()=>setComparison(true)}>Site comparison</button>
      <strong>{labels[props.mechanism]} · Madrid time</strong>
      {props.partial && <small>Partial CERRA history</small>}
    </div>}
    {legacy || comparison
      ? <SiteComparison {...props} points={props.points.map(p => p?.all ? null : p)}/>
      : <FogTimeline {...props}/>}
  </div>;
}

function SiteComparison(props) {
  const {mechanism, activeSlot} = props;
  const left = useComparisonHistory(props.points[0], props);
  const right = useComparisonHistory(props.points[1], props);
  const ranges = [left.history,right.history].filter(h => h?.partial);
  const first = ranges.reduce((date,h) => h.first > date ? h.first : date, props.first);
  const last = ranges.reduce((date,h) => h.last < date ? h.last : date, props.last);
  const controls = {...props, first, last, checking:left.loading || right.loading};
  const [view,setView] = useState("monthly");
  const a = useSite(0,controls,view === "years",left);
  const b = useSite(1,controls,view === "years",right);
  const sites = [a,b].filter(s => s.data);
  const local = props.source === "cerra";
  const zone = local ? "Madrid" : "UTC";
  const header = labels[mechanism] + " · " + first + " – " + last + " · " + zone;
  const same = a.point && b.point && (a.point.roiId ? a.point.roiId === b.point.roiId :
    a.point.lon === b.point.lon && a.point.lat === b.point.lat);
  return <div className="fog-profile">
    <div className="fp-top">
      <SitePicker site={a} controls={props}/><SitePicker site={b} controls={props}/>
      <strong>{header}</strong>
    </div>
    <div className="fp-notes">
      <span>Choose {local ? "a probe or region" : "a probe"} or click with the hand to set {mark(activeSlot)}. Use Place {mark(1-activeSlot)} to switch.</span>
      <span>{props.partial || ranges.length ? "Partial CERRA history. Profiles use only the published dates shared by the map and available sites." :
        "Modelled potential across the selected date range."} Frame filters apply only to the map.</span>
      {local && <span>Each region uses its own 30 m history. An hour needs complete data and favourable conditions over at least 25% of the polygon to count.</span>}
      {sites.map(({i,data}) => <small key={i} data-slot={i}>{mark(i)} · {number(data.validHours)} usable h</small>)}
    </div>
    {same && <small className="eco-caution">Both locations refer to the same {a.point.roiId ? "region" : "point"}. Choose a different location for B.</small>}
    {[a,b].map(site => site.error && <div key={site.i} data-slot={site.i}>{mark(site.i)} · <Failure site={site}/></div>)}
    {!a.point && !b.point && <div className="fp-intro">
      <strong>Which slope is more likely to meet low cloud?</strong>
      <p>Start on a valley floor. Choose Place B and click a nearby ridge. Compare their most favourable months, hours and winds.</p>
      <small>These rules describe weather that could produce fog. Confirming fog would require observations of cloud or visibility at the site.</small>
    </div>}
    {sites.length > 0 && <>
      <Summary sites={sites} local={local}/>
      <div className="fp-switch" role="group" aria-label="Fog profile charts">
        {Object.entries(views).map(([id,[label,,explanation]]) => <button key={id} type="button" aria-pressed={id === view}
          title={explanation} onClick={() => setView(id)}>{label}</button>)}
      </div>
      <ChartPanel key={view} {...{sites,view,first,last,mechanism,zone}}/>
    </>}
  </div>;
}
