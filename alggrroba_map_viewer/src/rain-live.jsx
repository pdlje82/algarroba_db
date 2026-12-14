import React, { useContext, useEffect, useMemo, useState } from "react";
import { MapImports } from "./map-imports.jsx";
import { api } from "./eco.js";
import { completeYears, cycles, monthNames, orderedMonths, totalLayer, validateYears } from "./rain-choices.js";
import { areaComparison, areaTrend, changeMonths, comparisons, seasonalShares } from "./rain-live.js";

const annual = cycles.annual[1];
const signed = n => !Number.isFinite(n) ? "—" : (n > 0 ? "+" : "") + n.toFixed(1);
const same = (a, b) => a.join() === b.join();
const modes = ["trend", "relative", "confidence", "difference", "share"];

export function ClimatePanel({ source, climate, update, layerId, chooseLayer, onClose, Years }) {
  const mode = layerId.slice("eco-rain-".length);
  const comparison = mode === "difference" || mode === "share";
  const total = !modes.includes(mode);
  const months = cycles[mode]?.[1] || climate.months;
  const [first, setFirst] = useState(months[0]);
  const [draft, setDraft] = useState(null);
  const years = completeYears(source, months);
  const values = draft || climate;
  const invalid = draft && validateYears(years, draft);
  function apply(next) {
    if (validateYears(completeYears(source, next.months), next)) return setDraft(next);
    setDraft(null);
    update(next);
  }
  function selectMonths(list, start) {
    setFirst(start);
    const sorted = orderedMonths(list, start);
    apply(changeMonths(source, climate, sorted));
    if (total) chooseLayer(totalLayer(sorted));
  }
  const available = completeYears(source, annual);
  return <div className="rain-form climate-panel" role="group" aria-label="Live rainfall periods">
    <div className="rain-top">
      <strong>{comparison ? "Compare periods" : total ? "Rainfall totals" : "Trend period"}</strong>
      <button type="button" aria-label="Close rainfall periods" onClick={onClose}>×</button>
    </div>
    {!comparison && !total && <>
      <div className="climate-presets">
        {[[years[0], years.at(-1)], [1991, 2020], [2008, years.at(-1)]].filter(([a,b]) =>
          a >= years[0] && b <= years.at(-1) && b-a >= 9).map((range, i) =>
          <button type="button" key={i} aria-pressed={same(range, values.trend)}
            onClick={() => apply({ ...climate, trend: range })}>{!i ? "Full record" : range.join("–")}</button>)}
      </div>
      <Years title="Trend" years={years} value={values.trend} change={trend => apply({ ...values, trend })} />
      <p>Choose at least ten complete years. The map recalculates from saved months as soon as the range is valid.</p>
    </>}
    {comparison && <>
      <div className="climate-presets">
        {comparisons.filter(c => !validateYears(available, { ...c, trend: [available[0],available.at(-1)] }))
          .map(({title, periodA, periodB}) => <button key={title} type="button"
            aria-pressed={same(periodA, values.periodA) && same(periodB, values.periodB) && same(months, annual)}
            onClick={() => { setFirst(1); apply({ ...changeMonths(source, climate, annual), periodA, periodB }); }}>
            <strong>{title}</strong>{periodA.join("–")} → {periodB.join("–")}</button>)}
      </div>
      <Years title="A · Earlier" years={years} value={values.periodA} change={periodA => apply({ ...values, periodA })} />
      <Years title="B · Later" years={years} value={values.periodB} change={periodB => apply({ ...values, periodB })} />
      <p>Presets use calendar years. Choose other years to update both comparison maps immediately.</p>
    </>}
    {invalid && <p role="alert">{invalid} The map keeps the last valid range.</p>}
    {mode !== "share" && <>
      <div className="rain-row climate-months">
        <select aria-label="Rainfall cycle" value={Object.keys(cycles).find(k => same(cycles[k][1], months)) || "custom"}
          onChange={e => { const next = cycles[e.target.value][1]; selectMonths(next, next[0]); }}>
          {Object.entries(cycles).map(([key, [title]]) => <option key={key} value={key}>{title}</option>)}
          <option value="custom" disabled>Custom months</option>
        </select>
        <label>Start cycle in
          <select aria-label="First month of cycle" value={first} onChange={e => selectMonths(months, Number(e.target.value))}>
            {monthNames.map((name, i) => <option key={name} value={i + 1}>{name}</option>)}
          </select>
        </label>
      </div>
      <div className="rain-months" role="group" aria-label="Months included in rainfall total">
        {orderedMonths(annual, first).map(m => <button key={m} type="button" aria-pressed={months.includes(m)}
          disabled={months.length === 1 && months.includes(m)}
          onClick={() => selectMonths(months.includes(m) ? months.filter(v => v !== m) : [...months, m], first)}>
          {monthNames[m - 1]}
        </button>)}
      </div>
      <p>{years.length} complete periods. The final month determines the year. Winter includes the previous December.</p>
    </>}
    <div className="rain-row rain-footer">
      {total && <button type="button" onClick={() => { update(changeMonths(source, climate, months)); chooseLayer("eco-rain-trend"); }}>
        Trend for these months</button>}
      {!total && mode !== "share" && <button type="button" onClick={() => chooseLayer(totalLayer(months))}>View totals</button>}
      <button type="button" className="rain-apply" onClick={onClose}>Done</button>
    </div>
  </div>;
}

function SeasonTable({ rows, climate, selectSeason }) {
  const seasons = seasonalShares(rows, climate);
  const max = Math.max(1, ...seasons.map(s => Math.abs(s.delta)));
  return <div className="season-report">
    <div className="season-table" role="group" aria-label="Seasonal shares of annual rainfall">
      <div><span>Season</span><span>{climate.periodA.join("–")}</span><span>{climate.periodB.join("–")}</span>
        <span>Share change</span><span>Points</span></div>
      {seasons.map(({key, amounts, shares, delta}) =>
        <button type="button" key={key} aria-pressed={climate.season === key} onClick={() => selectSeason(key)}>
          <strong>{cycles[key][0]}</strong>
          {amounts.map((mm, i) => <span key={i}>{mm == null ? "—" : mm.toFixed(1) + " mm"}
            <small>{shares[i] == null ? "—" : shares[i].toFixed(1) + "%"}</small></span>)}
          <i><b style={{width: Math.abs(delta) / max * 50 + "%", [delta > 0 ? "left" : "right"]: "50%",
            backgroundColor: delta > 0 ? "#70beef" : "#df9a61"}} /></i>
          <strong>{signed(delta)}</strong>
        </button>)}
    </div>
    <div className="season-help"><strong>Select a season to map its share.</strong>
      <p>Each row shows mean rainfall and its share of the annual mean. A shift from 20% to 25% adds 5 percentage points.</p>
      <small>Winter groups January, February and December of the same year. The four seasons cover one calendar year.</small>
    </div>
  </div>;
}

export function AreaReport({ region, climate, layerId, selectSeason }) {
  const token = useContext(MapImports).status?.token;
  const [data, setData] = useState(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    setData(null);
    api("regional-history", { municipalities: region.ids, rainOnly: true, summaryOnly: true }, token, controller.signal)
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(e => { if (!controller.signal.aborted) setData({error: e.message}); });
    return () => controller.abort();
  }, [region, token, retry]);
  const report = useMemo(() => {
    if (!data?.series) return null;
    if (layerId === "eco-rain-share") return null;
    if (layerId === "eco-rain-difference") {
      const [a, b] = areaComparison(data.series, climate.months, climate);
      if (a == null || b == null) return "Incomplete area totals";
      return a.toFixed(1) + " → " + b.toFixed(1) + " mm  ·  " + signed(b-a) + " mm" +
        (a > 0 ? " (" + signed(100 * (b-a) / a) + "%)" : "");
    }
    const { fit, percent, mean } = areaTrend(data.series, climate);
    const relative = layerId === "eco-rain-relative";
    if (!fit || (relative && percent == null)) return "Insufficient area data";
    const scale = relative ? 1000 / mean : 10;
    return signed(fit.slope * scale) + (relative ? "% per decade" : " mm per decade") +
      "  ·  95% interval " + signed(fit.lower * scale) + " to " + signed(fit.upper * scale);
  }, [data, climate, layerId]);
  if (data?.error) return <div role="alert">{data.error} <button type="button" onClick={() => setRetry(n => n+1)}>Retry</button></div>;
  if (!data) return <small>Reading municipal rainfall…</small>;
  return <div className="climate-report">
    <div className="area-estimate" title="Area-weighted rainfall over supported grid cells. Map filters and individual sample points do not change this summary.">
      <span>{region.ids.length} {region.ids.length === 1 ? "municipality" : "municipalities"} · {data.coverage.toFixed(1)}% coverage</span>
      <strong aria-live="polite">{report}</strong>
      {climate.dim && ["eco-rain-trend", "eco-rain-relative"].includes(layerId) &&
        <span className="dim-key">Muted cells include zero in their 95% interval</span>}
    </div>
    {layerId === "eco-rain-share" && <SeasonTable rows={data.series} climate={climate} selectSeason={selectSeason} />}
  </div>;
}
