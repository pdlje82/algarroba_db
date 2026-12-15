import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import { MapImports } from "./map-imports.jsx";
import { AreaReport, ClimatePanel } from "./rain-live.jsx";
import { changeMonths } from "./rain-live.js";
import { api, size } from "./eco.js";
import { completeYears, cycles, monthLabel, monthNames, orderedMonths, splitYears, totalLayer, validateYears } from "./rain-choices.js";
import "./rain.css";

const trendId = "eco-rain-trend";
const confidenceId = "eco-rain-confidence";
const changeId = "eco-rain-difference";
const relativeId = "eco-rain-relative";
const shareId = "eco-rain-share";
const summaries = [trendId, confidenceId, changeId, relativeId, shareId];
const keyOf = months => Object.keys(cycles).find(key => cycles[key][1].join() === months.join());

export function Years({ title, years, value, change }) {
  return <div className="rain-years">
    <strong>{title}</strong>
    {[0, 1].map(i => <select key={i} aria-label={title + (i ? " last year" : " first year")} value={value[i] ?? ""}
      onChange={event => change(i ? [value[0], Number(event.target.value)] : [Number(event.target.value), value[1]])}>
      {years.map(year => <option key={year}>{year}</option>)}
    </select>)}
  </div>;
}

function RainForm({ source, current, layerId, ready, onClose, region }) {
  const { status, connectionError } = useContext(MapImports);
  const token = status?.token;
  const preset = cycles[layerId.replace("eco-rain-", "")];
  const initial = preset?.[1] || current.months || cycles.annual[1];
  const [first, setFirst] = useState(initial[0]);
  const [months, setMonths] = useState(initial);
  const [view, setView] = useState(summaries.includes(layerId) ? layerId : trendId);
  const years = useMemo(() => completeYears(source, months), [source, months]);
  const [periods, setPeriods] = useState(() => initial.join() === current.months?.join()
    ? { periodA: current.periodA, periodB: current.periodB, trend: current.trendYears } : splitYears(years));
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [job, setJob] = useState(null);
  const [retry, setRetry] = useState(0);
  const invalid = !months.length ? "Select at least one month." : validateYears(years, periods);
  const payload = JSON.stringify({ ...(region ? { ids: region.ids, jobs: ["periods"] } : { jobs: ["rain"] }), rain: { months, ...periods } });
  const resultId = view === "total" ? totalLayer(months) : view;
  const busy = loading || !!job;
  const clearError = () => { setError(""); setRetry(r => r + 1); };

  function selectMonths(list, origin) {
    const next = orderedMonths(list, origin);
    setMonths(next);
    setFirst(origin);
    const available = completeYears(source, next);
    const defaults = splitYears(available);
    setPeriods(prev => {
      if (available.length < 10 || years.length < 10) return defaults;
      const previousDefaults = splitYears(years);
      return Object.fromEntries(Object.keys(prev).map(k => [k, prev[k].map((year, i) =>
        year === previousDefaults[k][i] ? defaults[k][i] : Math.max(available[0], Math.min(available.at(-1), year)))]));
    });
  }

  useEffect(() => {
    setError("");
    setPreview(null);
    if (!token || invalid || busy) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api(region ? "regional-plan" : "preview", JSON.parse(payload), token, controller.signal).then(result => {
        if (!controller.signal.aborted) setPreview({ ...result, retainedBytes: result.retainedBytes ?? result.retained, payload });
      }).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    }, 240);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [payload, token, retry, invalid]);

  async function prepare(event) {
    event.preventDefault();
    if (busy || invalid || preview?.blocked || preview?.payload !== payload) return;
    setLoading(true);
    setError("");
    try {
      const result = await api(region ? "regional-start" : "start",
        { ...JSON.parse(payload), ...(region && {confirmed: preview.jobs}) }, token);
      setJob(result);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }

  useEffect(() => {
    if (!job) return;
    if (job.state === "complete") {
      ready(resultId);
      return;
    }
    if (job.state === "failed" || job.state === "paused") {
      setError(job.detail || "The rainfall calculation failed. Check the monthly source.");
      setJob(null);
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api(region ? "regional-status" : "status", null, token, controller.signal).then(next => {
        if (!controller.signal.aborted) setJob(next);
      }).catch(e => {
        if (!controller.signal.aborted) {
          setJob(null);
          setError(e.message + " Check the Preparation panel before starting again.");
        }
      });
    }, 800);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [job, resultId, token, ready]);

  return <form className="rain-form" onSubmit={prepare}>
    <div className="rain-top">
      <strong>Rainfall periods</strong>
      <button type="button" aria-label="Close rainfall periods" onClick={onClose}>×</button>
    </div>
    <fieldset disabled={busy}>
      <div className="rain-row">
        <select aria-label="Rainfall cycle" value={keyOf(months) || "custom"} onChange={e => {
          const selected = cycles[e.target.value]?.[1];
          if (selected) selectMonths(selected, selected[0]);
        }}>
          {Object.entries(cycles).map(([key, [title]]) => <option key={key} value={key}>{title}</option>)}
          <option value="custom" disabled>Custom months</option>
        </select>
        <label>Start cycle in
          <select aria-label="First month of cycle" value={first} onChange={e => selectMonths(months, Number(e.target.value))}>
            {monthNames.map((name, i) => <option key={name} value={i + 1}>{name}</option>)}
          </select>
        </label>
        <button type="button" onClick={() => selectMonths([], first)}>Clear</button>
      </div>
      <div className="rain-months" role="group" aria-label="Months included in rainfall total">
        {orderedMonths(cycles.annual[1], first).map(m => <button key={m} type="button" aria-pressed={months.includes(m)}
          onClick={() => selectMonths(months.includes(m) ? months.filter(v => v !== m) : [...months, m], first)}>
          {monthNames[m - 1]}
        </button>)}
      </div>
      <p>{months.length ? monthLabel(months) + " · " + years.length + " complete periods. " : ""}
        A period belongs to the year of its last selected month. Every selected day must be present.</p>
      {years.length >= 10 && <>
        {[["trend", "Trend"], ["periodA", "A · Earlier"], ["periodB", "B · Later"]].map(([key, title]) =>
          <Years key={key} title={title} years={years} value={periods[key]} change={value => setPeriods({ ...periods, [key]: value })} />)}
        <p>Trend is the median of pairwise slopes, in mm per decade. The 95% interval assumes independent years.
          Change is the later mean minus the earlier mean in mm.</p>
        <div className="rain-row">
          <label>Open
            <select aria-label="Rainfall result" value={view} onChange={event => setView(event.target.value)}>
              <option value={trendId}>Trend</option><option value={confidenceId}>Trend confidence</option>
              <option value={changeId}>Change · B − A</option><option value="total">Period totals</option>
            </select>
          </label>
          <button type="button" onClick={() => setPeriods(splitYears(years))}>Reset years</button>
        </div>
      </>}
    </fieldset>
    {busy ? <div role="status">
      <strong>{job?.stage || "Preparing rainfall maps…"}</strong>
      <progress max={job?.total || 1} value={job?.total ? job.done : undefined} />
      <p>{job?.detail} Follow progress in Analysis → Preparation if you close this panel.</p>
    </div> : <>
      {invalid || connectionError || error || preview?.blocked
        ? <p role="alert">{invalid || connectionError || error || preview?.blocked}
          {error && <button type="button" onClick={clearError}>Retry</button>}</p>
        : <p>{preview ? "Saved monthly observations · No download · Up to " + size(preview.retainedBytes) + " retained" : "Checking saved observations…"}</p>}
      <div className="rain-row rain-footer">
        <small>Replaces the current custom total, trend and comparison. Monthly maps and presets stay available.</small>
        <button className="rain-apply" type="submit"
          disabled={!!(invalid || error || connectionError || preview?.blocked) || preview?.payload !== payload}>
          Calculate &amp; view
        </button>
      </div>
    </>}
  </form>;
}

function RainKey({ item }) {
  if (!summaries.includes(item.id) || !item.legend?.length) return null;
  if (item.id === confidenceId) {
    return <div className="rain-key" aria-label="95% confidence categories">
      {item.legend.map(({text, color}) => <span key={text} title={text === "Unresolved"
        ? "The 95% trend interval includes zero." : "The 95% trend interval excludes zero."}>
        <i style={{ backgroundColor: color }} />{text}
      </span>)}
    </div>;
  }
  const first = item.legend[0];
  const last = item.legend.at(-1);
  const limit = parseFloat(last.text);
  const scale = item.legend.map(({ color, text }) => color + " " + (50 + parseFloat(text) / limit * 50) + "%").join(", ");
  return <div className="rain-key" aria-label="Rainfall change scale" title={item.id === shareId
    ? "Brown means a smaller share of annual rainfall and blue a larger share." : "Zero is neutral. Brown means drier and blue means wetter."}>
    {parseFloat(first.text)}<i className="rain-gradient" style={{ background: "linear-gradient(to right, " + scale + ")" }} />+{limit}
  </div>;
}

export function RainSelector({ manifest, layers = manifest.layers, layerId, chooseLayer, climate: settings, update }) {
  const { loadMaps } = useContext(MapImports);
  const [editing, setEditing] = useState(false);
  const toggle = useRef(null);
  const wrapper = useRef(null);
  const region = manifest.regional?.rainfall?.ready ? manifest.regional : null;
  const current = region?.rainfall.difference || manifest.eco?.rain || {};
  const source = manifest.layers.find(l => l.id === "eco-rain")?.frames || [];
  const climate = useMemo(() => settings && layerId === shareId
    ? changeMonths(source, settings, cycles.annual[1]) : settings, [settings, layerId, source]);
  const choices = layers.filter(l => l.id.startsWith("eco-rain") && l.frames?.length);
  const item = choices.find(l => l.id === layerId);
  const open = () => setEditing(true);
  const close = () => { setEditing(false); toggle.current?.focus(); };
  useEffect(() => {
    if (!editing) return;
    const away = e => { if (!wrapper.current?.contains(e.target)) setEditing(false); };
    const escape = e => { if (e.key === "Escape") close(); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", escape);
    };
  }, [editing]);
  const ready = useMemo(() => id => { setEditing(false); loadMaps([id]); }, [loadMaps]);
  if (!item) return null;
  const months = item.frames[0].months || current.months || cycles.annual[1];
  const interval = monthLabel(months);
  const summary = layerId === "eco-rain-daily" ? "Daily total · mm" : layerId === trendId ? interval + " · mm per decade"
    : layerId === relativeId ? interval + " · % per decade"
    : layerId === shareId ? cycles[climate.season][0] + " · Share change in percentage points"
    : layerId === confidenceId ? interval + " · 95% slope interval"
    : layerId === changeId ? interval + " · Later − earlier, mm"
    : layerId === "eco-rain-anomaly" ? "Difference from monthly mean · mm"
    : layerId === "eco-rain" ? "Complete months · mm"
    : interval + " · Complete totals, mm";
  return <section className="rain-tools" aria-label="Rainfall maps" ref={wrapper}>
    <div className="rain-row">
      <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden="true">
        <path d="M6 14a5 5 0 1 1 1-10 6.5 6.5 0 0 1 12 4 3.5 3.5 0 0 1 0 7H7M8 18l-1 2m6-2-2 4m7-4-1 2" />
      </svg>
      <select aria-label="Rainfall map" value={layerId} onChange={e => { setEditing(false); chooseLayer(e.target.value); }}>
        {choices.map(l => <option key={l.id} value={l.id}>{l.title}</option>)}
      </select>
      <span>{summary}</span>
      <RainKey item={item} />
      {climate && summaries.includes(layerId) && <strong className="climate-range">{item.frames[0].label}</strong>}
      {climate && [trendId, relativeId].includes(layerId) && <label className="climate-dim"
        title="Mute cells whose pointwise 95% trend interval includes zero. Assumes independent years, with no adjustment for multiple tests.">
        <input type="checkbox" checked={climate.dim} onChange={e => update({ ...climate, dim: e.target.checked })} />
        Dim uncertain</label>}
      <button type="button" ref={toggle} aria-expanded={editing} onClick={editing ? close : open}>
        Months &amp; years <span aria-hidden="true">{editing ? "⌃" : "⌄"}</span>
      </button>
    </div>
    {climate && summaries.includes(layerId) && <AreaReport region={region} climate={climate} layerId={layerId}
      selectSeason={season => update({ ...settings, season })} />}
    {editing && (climate ? <ClimatePanel source={source} climate={climate} update={update} layerId={layerId}
      chooseLayer={chooseLayer} onClose={close} Years={Years} />
      : region && !region.liveRain ? <div className="rain-form">Open Map Viewer again for live rainfall analysis.
        Leave the current command window open while an import is running.</div>
      : <RainForm key={layerId} region={region} source={source} current={current} layerId={layerId} ready={ready} onClose={close} />)}
  </section>;
}
