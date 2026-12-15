import React, { useId, useLayoutEffect, useRef, useState } from "react";
import { number } from "./eco.js";
import { eventDifference } from "./rain-event-stats.js";
import { LayerHint } from "./layer-hint.jsx";
import { ChartNavigation, useChartView, usePlotDrag } from "./chart-navigation.jsx";
import "./rain-event-charts.css";

const bins = ["<5", "5–<10", "10–<20", "20–<50", "50–<100", "≥100"];
const finite = Number.isFinite;
const clamp = (n, last) => Math.max(0, Math.min(last, n));
function valueText(value, digits = 2) {
  const resolution = 10 ** -digits;
  return value > 0 && value < resolution ? "<" + number(resolution, digits) : number(value, digits);
}

function usePlot() {
  const ref = useRef(null);
  const [size, setSize] = useState({width: 640, height: 100});
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([{contentRect}]) => setSize(contentRect));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return { ref, width: size.width, height: size.height };
}

function yearAxis(rows, width, left, {start,span}) {
  const right = Math.max(left + 1, width - 18);
  const step = (right - left) / (rows.length * span);
  const x = i => left + step * (i + .5 - start * rows.length);
  const pick = event => {
    const offset = event.clientX - event.currentTarget.getBoundingClientRect().left;
    return clamp(Math.round((offset - x(0)) / step), rows.length - 1);
  };
  const visible = rows.map((row,i) => i).filter(i => x(i) >= left && x(i) <= right);
  const first = visible[0], last = visible.at(-1);
  // Use round year multiples between the first and last visible years.
  const spacing = Math.ceil(40 / step);
  const interval = [1,2,5,10,20,25,50].find(n => n >= spacing) ?? spacing;
  const ticks = visible.filter(i => i === first || (i-first >= spacing &&
    (i === last || (last-i >= spacing && rows[i].year % interval === 0))));
  const labels = y => ticks.map(i =>
    <text key={i} x={x(i)} y={y} textAnchor="middle">{rows[i].year}</text>);
  return {right, step, x, pick, labels};
}

function differenceText(a, b, unit, digits) {
  const delta = eventDifference(a, b);
  if (delta === null) return "—";
  const value = Math.abs(delta) < .5 * 10 ** -digits ? "0" : (delta>0 ? "+" : "") + number(delta,digits);
  return value + " " + (unit === "%" ? "percentage points" : unit);
}

function EventTrack({rows, track, hint, bottom, index, select, jump, windowYears, second, other, nav}) {
  const {ref,width,height} = usePlot();
  const clip = useId();
  const {key,label,unit,digits,mean,fitted} = track;
  const left = 48, top = 9, base = Math.max(top+1,height - (bottom ? 22 : 8));
  const {right,step,x,pick,labels} = yearAxis(rows,width,left,nav.x);
  const drag = usePlotDrag(nav, {
    left,right,top,bottom:base,count:rows.length,yKey:key,
    onHover:event => select(pick(event)),
    onSelect:event => {const i = pick(event); select(i); jump(rows[i].date);}
  });
  const groups = [{values:rows.map(r => r.partial ? null : r[key]), mean, fitted}];
  if (second) groups.push({values:second.map(r => r.partial ? null : r[key]), mean:other.mean, fitted:other.fitted});
  const all = groups.flatMap(g=>[...g.values, ...(g.mean || []), ...(g.fitted || [])]).filter(finite);
  const {start,span} = nav.y(key);
  const minimum = Math.min(0,...all);
  const range = Math.max(unit === "%" ? 100 : .1, ...all) - minimum;
  const low = minimum + start * range, high = low + span * range;
  const y = v => base - (v - low) / (high - low) * (base - top);
  const bar = Math.min(34,step * (second ? .38 : .76));
  const path = (series,offset) => series.map((v,i) => !finite(v) ? "" :
    (finite(series[i-1]) ? "L" : "M") + (x(i)+offset) + "," + y(v)).join("");
  const ticks = [low, Math.min(y(low)-y(0), y(0)-y(high)) > 13 ? 0 : (low+high)/2, high];
  const precision = clamp(Math.ceil(-Math.log10((high-low)/2))+1, 4);
  const format = v => finite(v) ? valueText(v,digits) + " " + unit : "—";

  return <div className={"event-track" + (bottom ? " event-bottom" : "")}>
    <div className="event-reading">
      <LayerHint as="strong" className="event-measure" hint={hint} indicator={false}>{label}</LayerHint>
      {second ? <>
        <span>{rows[index].year}</span>
        <span className="event-group-a">A · {format(groups[0].values[index])}</span>
        <span className="event-group-b">B · {format(groups[1].values[index])}</span>
        <span>B − A · <b>{differenceText(groups[0].values[index],groups[1].values[index],unit,digits)}</b></span>
      </> : <>
        <span>{rows[index].year} · <b>{rows[index].partial ? "Incomplete" : format(groups[0].values[index])}</b></span>
        {mean && <span className="event-mean">{windowYears}-yr mean · {format(mean[index])}</span>}
        {fitted && <span className="event-fit">Trend · {format(fitted[index])}</span>}
      </>}
    </div>
    <svg ref={ref} aria-hidden="true" {...drag}>
      <defs><clipPath id={clip}>
        <rect x={left} y={top} width={right-left} height={base-top+1}/>
      </clipPath></defs>
      {ticks.map(v => <g key={v}>
        <line x1={left} x2={right} y1={y(v)} y2={y(v)} className="event-grid"/>
        <text x={left-6} y={y(v)+4} textAnchor="end">{number(v,precision)}</text>
      </g>)}
      <g clipPath={"url(#"+clip+")"}>
        {groups.map(({values},i) => {
          const offset = second ? (i ? .55 : -.55)*bar : 0;
          const slash = Math.min(2,bar*.45);
          return <g key={i} fill={second ? "currentColor" : "var(--event-color)"}
            className={second ? (i ? "event-group-b" : "event-group-a") : undefined}>
            {values.map((v,j) => finite(v) ?
              <rect key={j} x={x(j)+offset-bar/2} y={y(v)} width={bar} height={Math.max(1,y(0)-y(v))}
                rx={Math.min(1.5,bar/4)} opacity={index === j ? 1 : second ? .52 : .68}/> :
              <path key={j} d={"M"+(x(j)+offset-slash)+","+(y(0)-1)+"l"+(2*slash)+",-5"} stroke="#94a8a2"/>)}
          </g>;
        })}
        {groups.map(({values,mean,fitted},i) => {
          const offset = second ? (i ? .55 : -.55)*bar : 0;
          return <g key={i} className={second ? (i ? "event-group-b" : "event-group-a") : undefined}>
            {mean && <path className="event-smooth" d={path(mean,offset)}/>}
            {fitted && <path className="event-trend" d={path(fitted,offset)}/>}
            {finite(values[index]) && <circle cx={x(index)+offset} cy={y(values[index])} r={Math.min(3.5,bar/2+1)}
              fill={second ? "currentColor" : "var(--event-color)"} stroke="#0e1e1a"/>}
          </g>;
        })}
        <line x1={x(index)} x2={x(index)} y1={top} y2={base} stroke="#e2fff7" opacity=".8"/>
      </g>
      {bottom && labels(height - 5)}
    </svg>
  </div>;
}

function binValue(row, i, volume) {
  if (!volume) return row.binCount?.[i];
  return row.total > 0 && finite(row.binDepth?.[i]) ? 100 * row.binDepth[i] / row.total : null;
}

function heatReading(row, bin, volume) {
  if (row.partial) return "Incomplete";
  const count = row.binCount[bin];
  const spells = valueText(count) + (count === 1 ? " spell" : " spells");
  if (!row.total) return volume ? "No rainfall · share undefined" : spells + " · No rainfall";
  const amount = valueText(row.binDepth[bin]) + " mm";
  const share = valueText(binValue(row, bin, true), 1) + "%";
  return volume ? amount + " of " + valueText(row.total) + " mm (" + share + ") · " + spells
    : spells + " · " + amount + " · " + share + " of rain";
}

function EventHeatmap({rows, volume, index, bin, select, jump, sharedMax, name, className, nav}) {
  const {ref,width,height} = usePlot();
  const hatch = useId();
  const clip = useId();
  const left = 69, base = Math.max(1,height - 22);
  const {right,step,x,pick,labels} = yearAxis(rows,width,left,nav.x);
  const {start,span} = nav.y("bins");
  const h = base / (bins.length * span);
  const origin = base + start * bins.length * h;
  const y = b => origin - (b + 1) * h;
  const pickBin = event => {
    const offset = event.clientY - event.currentTarget.getBoundingClientRect().top;
    return clamp(Math.floor((origin - offset) / h), bins.length - 1);
  };
  const drag = usePlotDrag(nav, {
    left,right,top:0,bottom:base,count:rows.length,yKey:"bins",levels:bins.length,
    onHover:event => select(pick(event),pickBin(event)),
    onSelect:event => {const i = pick(event); select(i,pickBin(event)); jump(rows[i].date);}
  });
  const cells = rows.map(row => bins.map((_,b) => binValue(row,b,volume)));
  const max = volume ? 100 : sharedMax ?? Math.max(1,...cells.flat().filter(finite));
  const fill = v => !finite(v) ? "url(#"+hatch+")" : !v ? "#293d3a" :
    v < max/2 ? "color-mix(in srgb, #4bc5c8 "+(200*v/max)+"%, #235080)"
              : "color-mix(in srgb, #ffe197 "+(200*v/max-100)+"%, #4bc5c8)";
  const row = rows[index];
  return <div className="event-heatmap">
    <div className="event-reading">
      {name && <span className={className}>{name}</span>}
      <strong>{row.year} · {bins[bin]} mm</strong>
      <span>{heatReading(row,bin,volume)}</span>
      <span className="event-scale">0 <i/> {valueText(max)} {volume ? "% of all rain" : "spells"}</span>
    </div>
    <svg ref={ref} aria-hidden="true" {...drag}>
      <defs>
        <clipPath id={clip}><rect x={left} y={0} width={right-left} height={base}/></clipPath>
        <pattern id={hatch} patternUnits="userSpaceOnUse" width="5" height="5">
          <path d="M0,5L5,0" stroke="#60736f"/>
        </pattern>
      </defs>
      {bins.map((label,b) => {
        const top = Math.max(0,y(b)), bottom = Math.min(base,y(b)+h);
        return bottom-top >= 11 && <text key={b} x={left-7} y={(top+bottom)/2+4} textAnchor="end"
          className={bin === b ? "event-bin" : ""}>{label}</text>;
      })}
      <g clipPath={"url(#"+clip+")"}>
        {cells.map((column,i) => <g key={i}>
          {column.map((value,b) => <rect key={b} x={x(i)-step/2} y={y(b)}
            width={step * .93} height={h-1} fill={fill(value)}/>)}
      </g>)}
      <rect x={x(index)-step/2} y={0} width={step} height={base-1}
        stroke="#f1fff8" fill="none" opacity=".55"/>
      <rect x={x(index)-step/2} y={y(bin)} width={step} height={h-1}
        stroke="#fff" strokeWidth={Math.min(2,step/3)} fill="none"/>
      </g>
      {labels(height-5)}
    </svg>
    {!name && <small>Rows group wet spells by total rain in mm · Grey means zero · Hatching means unavailable</small>}
  </div>;
}

export function EventCharts({rows,tracks,hints,mode,windowYears,jump,currentYear,second,other,labels}) {
  const heat = mode !== "charts";
  const volume = mode === "volume";
  const [cursor, setCursor] = useState(null);
  const nav = useChartView([rows[0]?.year,rows.at(-1)?.year,mode,...tracks.map(t => t.key)].join("/"));
  if (!rows.length) return <p>No complete periods for this selection.</p>;
  const last = rows.length - 1;
  const target = rows.findIndex(r => r.year === currentYear);
  const fallback = finite(currentYear) && currentYear < rows[0].year ? 0 : last;
  const index = rows[cursor?.index] ? cursor.index : target < 0 ? fallback : target;
  const bin = cursor?.bin ?? 0;
  const item = rows[index];
  function select(index, bin = 0) {
    if (cursor?.index !== index || cursor?.bin !== bin) setCursor({index,bin});
  }
  function keyDown(event) {
    const key = event.key;
    if (key === "Escape" || key === "0") return nav.reset();
    if (!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown","Home","End","Enter"].includes(key)) return;
    event.preventDefault();
    if (key === "Enter") return jump(item.date);
    const forward = key === "ArrowRight" || key === "ArrowUp";
    const vertical = heat && ["ArrowUp","ArrowDown"].includes(key);
    const next = vertical ? index : key === "Home" ? 0 : key === "End" ? last : clamp(index + (forward ? 1 : -1),last);
    const depth = vertical ? clamp(bin + (forward ? 1 : -1),bins.length - 1) : bin;
    nav.reveal("x",(next+.5)/rows.length);
    if (heat) nav.reveal("bins",(depth+.5)/bins.length);
    select(next,depth);
  }
  const describe = (row,series) => row.partial ? "Incomplete" : heat ?
    bins[bin]+" mm, "+heatReading(row,bin,volume) :
    series.map(t => t.label+" "+(finite(row[t.key]) ? valueText(row[t.key],t.digits)+" "+t.unit : "unavailable") +
      (finite(t.mean?.[index]) ? ", "+windowYears+"-year mean "+valueText(t.mean[index],t.digits)+" "+t.unit : "")
    ).join(", ");
  const reading = second ? labels.north+", "+describe(item,tracks)+", "+labels.south+", "+describe(second[index],other)
    : describe(item,tracks);
  const sharedMax = second && heat && !volume ? Math.max(1,...[...rows,...second].flatMap(r => r.binCount ?? []).filter(finite)) : null;
  return <>
    <ChartNavigation nav={nav}/>
    <div className={"rain-event-plots"+(second ? " event-overlay" : "")} role="slider" tabIndex={0}
      aria-label={heat ? "Rainfall distribution. Left and right change year, up and down change depth class. Enter opens the map."
        : "Rainfall events by year. Left and right change year. Enter opens the map."}
      aria-valuemin={rows[0].year} aria-valuemax={rows[last].year}
      aria-valuenow={item.year} aria-valuetext={item.year+", "+reading}
      onPointerLeave={() => setCursor(null)} onBlur={() => setCursor(null)} onKeyDown={keyDown}>
      {heat ? <>
        <EventHeatmap {...{rows,volume,index,bin,select,jump,sharedMax,nav}} name={second && "A"} className="event-group-a"/>
        {second && <>
          <EventHeatmap {...{volume,index,bin,select,jump,sharedMax,nav}} rows={second} name="B" className="event-group-b"/>
          <small>B − A · {differenceText(binValue(item,bin,volume),binValue(second[index],bin,volume),
            volume ? "%" : "spells",volume ? 1 : 2)} · Shared scale · Grey means zero · Hatching means unavailable</small>
        </>}
      </> :
        tracks.map((track,i) => <EventTrack key={i} hint={hints[track.key]} bottom={i===tracks.length-1}
          {...{rows,track,index,select,jump,windowYears,second,nav}} other={other?.[i]}/>)}
    </div>
  </>;
}
