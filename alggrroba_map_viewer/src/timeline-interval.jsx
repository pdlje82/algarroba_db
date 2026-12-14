import React, { memo, useMemo, useRef, useState } from "react";
import { entryTitle, layerYears, niceDate } from "./timeline.js";
import "./timeline-interval.css";

export const allYears = { exact: false, years: [], from: "", through: "" };

export const TimelineInterval = memo(function TimelineInterval({ layer, range, onChange, count, skipped, lastEntry }) {
  const options = useMemo(() => layerYears(layer), [layer]);
  const { exact, years, from, through } = range;
  const [multiple, setMultiple] = useState(false);
  const anchor = useRef(years.at(-1));
  const reversed = exact && from && through && from > through;

  function selectYear(year, extend) {
    if (!multiple) {
      anchor.current = year;
      onChange({ ...range, years: [year] });
      return;
    }
    const next = new Set(years);
    if (extend && anchor.current && years.length) {
      const first = options.indexOf(anchor.current);
      const last = options.indexOf(year);
      for (const value of options.slice(Math.min(first, last), Math.max(first, last) + 1)) next.add(value);
    } else {
      if (next.has(year)) next.delete(year);
      else next.add(year);
      anchor.current = year;
    }
    onChange({ ...range, years: [...next] });
  }

  return <div className="timeline-interval" role="group" aria-label="Timeline interval">
    <div className="interval-controls">
      <button className="interval-all" aria-pressed={!exact && !years.length} onClick={() => onChange(allYears)}>
        All years
      </button>
      {exact ? <div className="range">
        <label>From <input type="date" aria-label="Start date" value={from} max={through || undefined}
          onChange={(event) => onChange({ ...range, from: event.target.value })} /></label>
        <label>To <input type="date" aria-label="End date" value={through} min={from || undefined}
          onChange={(event) => onChange({ ...range, through: event.target.value })} /></label>
      </div> : <div className="interval-years" role="group" aria-label="Playback years"
        style={{ "--year-count": options.length }}>
        {options.map((year) => <button key={year} aria-pressed={years.includes(year)}
          onClick={(event) => selectYear(year, event.shiftKey)}>{year}</button>)}
      </div>}
      <button className="interval-mode" onClick={() => onChange({ ...range, exact: !exact })}>
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
          strokeLinecap="round" aria-hidden="true">
          <rect x="3" y="5" width="18" height="16" rx="3" />
          <path d="M7 3v4m10-4v4M3 10h18M8 15h1m6 0h1" />
        </svg>
        {exact ? "Choose years" : "Exact dates"}
      </button>
    </div>
    <div className="timeline-footer">
      <span role="status">
        {reversed ? "Start date must be on or before the end date." : !lastEntry ? "No dates match these filters." : <>
          <strong>{count}</strong>{skipped > 0 && " · " + skipped.toLocaleString() + " skipped in playback"}
          {" · Latest " + (lastEntry.frame?.interval === "month" ? entryTitle(lastEntry, layer) : niceDate(lastEntry.date))}
        </>}
      </span>
      {!exact && options.length > 1 && <div className="interval-selection">
        {multiple && options.length > 2 && <span className="interval-hint">Shift-click for a range</span>}
        <label title={multiple ? "Click years to add or remove them" : "Click a year to show only that year"}>
          <input type="checkbox" checked={multiple} onChange={event => setMultiple(event.target.checked)} />
          Select multiple
        </label>
      </div>}
    </div>
  </div>;
});
