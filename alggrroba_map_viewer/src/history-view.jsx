import React, { useEffect, useMemo, useState } from "react";
import { api, number } from "./eco.js";
import { dryYears } from "./dry-spells.js";
import { rollingMean, periodRows, senTrend, trendRange, rainfallFit } from "./history-statistics.js";
import { cycles, monthLabel } from "./rain-choices.js";
import { EVENTS } from "./rain-event-stats.js";
import "./history-view.css";

export const DRY = "Longest dry spell";
const dayLabel = new Intl.DateTimeFormat("en-GB", { day:"numeric", month:"short", year:"numeric", timeZone:"UTC" });
export const shortDate = date => dayLabel.format(new Date(date));
const perDecade = (v, digits) => (v > 0 ? "+" : "") + number(10 * v, digits);

function useDaily(query, token) {
  const [last, setLast] = useState(null);
  const cache = last?.query === query ? last : null;
  useEffect(() => {
    if (!query || !token || cache) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const daily = await api("daily-rain", JSON.parse(query), token, controller.signal);
        if (!controller.signal.aborted) setLast({query,daily});
      } catch (reason) {
        if (!controller.signal.aborted) setLast({query,error:reason.message === "Unknown import endpoint."
          ? "Close the viewer command window and reopen the viewer to enable daily rainfall." : reason.message});
      }
    },120);
    return () => { clearTimeout(timer); controller.abort(); };
  },[query, token, cache]);
  return { ...cache, retry: () => setLast(null) };
}

// Trend inputs always represent complete reporting periods, independent of
// the moving average, visible map date and slider playback range.
export function useHistoryView(metric, rows, keys, query, token) {
  const [period, setPeriod] = useState("monthly");
  const [dryPeriod, setDryPeriod] = useState("annual");
  const [limit, setLimit] = useState(1);
  const [smooth, setSmooth] = useState(true);
  const [trend, setTrend] = useState(true);
  const [windowYears, setWindowYears] = useState([]);
  const dry = metric === DRY, rain = metric === "Rainfall";
  const enabled = dry || rain || metric === "Greenness";
  const cycle = !enabled ? "monthly" : dry ? dryPeriod : period;
  const monthly = cycle === "monthly";
  const { daily, error, retry } = useDaily(dry ? query : null, token);
  const results = useMemo(() => {
    if (!enabled) return {rows, keys, lines:[]};
    const series = dry ? Object.keys(daily?.series ?? {}) : keys;
    const months = (cycles[cycle] || cycles.annual)[1];
    const totals = dry ? dryYears(daily, limit, cycle === "hydro")
      : periodRows(rows, series, months, rain ? "sum" : "mean");
    const plotted = monthly ? rows : totals;
    const range = rain && trend ? trendRange(totals, windowYears) : null;
    // Wildfire references remain contextual. Only the burned selection gets
    // overlays, or both exposures when the north/south comparison is active.
    const targets = series[0] === "north" ? series : series.slice(0,1);
    const lines = targets.map(key => {
      const complete = totals.filter(r => !r.partial && Number.isFinite(r[key]));
      const relative = range && rainfallFit(complete, key, range.from, range.to);
      const fit = relative ? relative.fit : trend && senTrend(complete, key);
      const peak = dry && complete.reduce((best,r) => !best || r[key] > best[key] ? r : best, null);
      return { key, count:relative?.count ?? complete.length, fit, peak, relative,
        mean: monthly && smooth ? rollingMean(rows, key) : null,
        // On the monthly rain axis the fitted annual total is shown as mm/month.
        fitted: fit && plotted.map(row => {
          const y = row.year ?? +row.date.slice(0,4);
          if (y < fit.first || y > fit.last) return null;
          const time = monthly ? y + (+row.date.slice(5,7) - 6.5)/12 : y;
          return (fit.intercept + fit.slope * (time - fit.first)) / (rain && monthly ? 12 : 1);
        }),
      };
    });
    return {rows:plotted, keys:series, lines, range};
  }, [enabled, rows, keys, cycle, dry, rain, daily, limit, trend, smooth, monthly, windowYears]);
  return {...results, enabled, dry, rain, cycle, monthly, period:cycles[cycle], setPeriod:dry ? setDryPeriod : setPeriod,
    limit, setLimit, smooth, setSmooth, trend, setTrend, setWindowYears, loading:dry && !daily && !error, error, retry};
}

function TrendYears({range:{years, from, to}, onChange}) {
  return <div className="history-years" role="group" aria-label="Chart trend period"
    title="These years change the chart trend only. The map has its own period.">
    Chart only
    <select aria-label="Chart trend start year" value={from}
      onChange={event => onChange([Number(event.target.value), to])}>
      {years.map(year => <option key={year} disabled={year > to - 9}>{year}</option>)}
    </select>
    –
    <select aria-label="Chart trend end year" value={to}
      onChange={event => onChange([from, Number(event.target.value)])}>
      {years.map(year => <option key={year} disabled={year < from + 9}>{year}</option>)}
    </select>
    <button type="button" aria-label="Reset chart trend to all years" onClick={() => onChange([])}
      disabled={from === years[0] && to === years.at(-1)}>All</button>
  </div>;
}

export function HistoryControls({view:v, select, events}) {
  if (!v.enabled) return null;
  return <div className="history-tools">
    <select value={v.cycle} aria-label="Chart period" onChange={event => v.setPeriod(event.target.value)}>
      {!v.dry && <option value="monthly">Monthly</option>}
      {Object.entries(cycles).map(([id,[label,months]]) => (!v.dry || months.length === 12) &&
        <option value={id} key={id}>{id==="annual" ? "Annual" : label + " · " + monthLabel(months)}</option>)}
    </select>
    {v.dry && <label>Dry below
      <select aria-label="Dry day threshold" value={v.limit} onChange={event => v.setLimit(Number(event.target.value))}>
        {[0.1,1,2,5,10].map(mm => <option value={mm} key={mm}>{mm} mm/day</option>)}
      </select>
    </label>}
    {v.monthly && <label title="Average of this month and the preceding eleven. Gaps interrupt the line.">
      <input type="checkbox" checked={v.smooth} onChange={event => v.setSmooth(event.target.checked)} />
      <i className="history-solid" />12-month mean</label>}
    <label title="Theil–Sen slope from at least ten complete years or seasons">
      <input type="checkbox" checked={v.trend} onChange={event => v.setTrend(event.target.checked)} />
      <i className="history-dash" />Trend</label>
    {v.range?.years.length >= 10 && <TrendYears range={v.range} onChange={v.setWindowYears} />}
    {events && (v.rain || v.dry) && <button type="button" className="event-shortcut" onClick={() => select(EVENTS)}>Rainfall events</button>}
    {(v.rain || v.dry) && <button type="button" onClick={() => select(v.dry ? "Rainfall" : DRY)}>
      {v.dry ? "Rainfall" : "Dry spells"}</button>}
  </div>;
}

export function TrendSummary({view:v}) {
  if (!v.enabled || (!v.trend && !v.dry) || !v.lines.length) return null;
  const unit = v.dry ? "days" : v.rain ? "mm" : "NDVI";
  const digits = unit === "NDVI" ? 3 : 1;
  const basis = v.dry ? "Longest dry spell" : (v.monthly ? "Annual" : v.period[0]) + (v.rain ? " rainfall" : " mean NDVI");
  return <aside className="history-summary" aria-label="Chart statistics">
    <strong>{basis}{v.trend && " · trend per decade"}</strong>
    {v.lines.map(({fit,count,key,peak,relative}) => <div key={key} className="history-stat">
      {v.lines.length > 1 && <b>{key === "north" ? "North" : "South"} · </b>}
      {v.trend && (fit ? <>
        <strong>{perDecade(fit.slope,digits)} {unit}
          {relative?.percent != null && " (" + (relative.percent > 0 ? "+" : "") + number(relative.percent,1) + "%)"}
        </strong> · {fit.first}–{fit.last} · {fit.count} years
        {relative && <small>{relative.percent == null ? "Zero mean. Percentage undefined."
          : "Relative to the selected period mean of " + number(relative.mean,1) + " mm."}</small>}
        <small>95% interval {perDecade(fit.lower,digits)} to {perDecade(fit.upper,digits)} {unit}
          {fit.lower <= 0 && fit.upper >= 0 && " · direction uncertain"}</small>
      </> : <small>{count} complete periods. A trend needs at least 10.</small>)}
      {peak && <small>Longest in complete years · <b>{peak[key]} days</b>
        {peak[key] > 0 && " · "+shortDate(peak.spells[key].start)+" – "+shortDate(peak.spells[key].end)}</small>}
    </div>)}
    {v.dry && <small>Each day below {v.limit} mm counts. Stored soil water and irrigation can still supply plants.</small>}
    {v.rain && v.monthly && <small>The dashed line shows fitted annual rainfall divided by 12.</small>}
  </aside>;
}
