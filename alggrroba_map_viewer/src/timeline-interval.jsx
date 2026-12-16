import React, { memo, useLayoutEffect, useMemo, useRef, useState } from "react";
import { entryTitle, layerYears, niceDate } from "./timeline.js";
import "./timeline-interval.css";

export const allYears = { exact: false, years: [], from: "", through: "" };

function YearStrip({ options, years, selectYear }) {
  const strip = useRef(null);
  useLayoutEffect(() => {
    const row = strip.current;
    // Restore the selected year when returning from exact dates. Scrolling
    // during playback is independent of the timeline position and selection.
    row.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
    function wheel(event) {
      if (event.ctrlKey || event.shiftKey || event.deltaX || !event.deltaY || row.scrollWidth <= row.clientWidth) return;
      const step = event.deltaMode === 1 ? 32 : event.deltaMode === 2 ? row.clientWidth : 1;
      const before = row.scrollLeft;
      row.scrollLeft += event.deltaY * step;
      if (row.scrollLeft !== before) event.preventDefault();
    }
    row.addEventListener("wheel", wheel, { passive: false });
    return () => row.removeEventListener("wheel", wheel);
  }, []);

  function navigate(event) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const button = event.currentTarget;
    const next = { ArrowLeft: button.previousElementSibling, ArrowRight: button.nextElementSibling,
      Home: strip.current.firstElementChild, End: strip.current.lastElementChild }[event.key];
    if (!next) return;
    event.preventDefault();
    next.focus({ preventScroll: true });
    next.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  return <div className="interval-years" role="group" aria-label="Playback years" ref={strip}>
    {options.map(year => <button key={year} aria-pressed={years.includes(year)}
      onKeyDown={navigate} onClick={event => {
        event.currentTarget.scrollIntoView({ block: "nearest", inline: "nearest" });
        selectYear(year, event.shiftKey);
      }}>{year}</button>)}
  </div>;
}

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
      </div> : <YearStrip options={options} years={years} selectYear={selectYear} />}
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
          {!exact && years.length > 1 && " · " + years.length + " selected years"}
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
