import React from "react";
import { niceDate } from "./timeline.js";
import { LayerHint } from "./layer-hint.jsx";
import "./map-history.css";

export function statusDate(value) {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}/.test(value) ? niceDate(value.slice(0, 10)) : "";
}

export function statusRange(from, through) {
  const first = statusDate(from);
  const last = statusDate(through);
  return first && last && first !== last ? first + " – " + last : first || last;
}

function captureRow(label, dates) {
  const counts = new Map();
  for (const date of dates) {
    const year = Number(date.slice(0, 4));
    counts.set(year, (counts.get(year) || 0) + 1);
  }
  return { label, counts, total: dates.length };
}

function CaptureHistory({ sourceDates = [], processedDates }) {
  const rows = [captureRow("Original", sourceDates)];
  if (processedDates) rows.push(captureRow("Gap-filled", processedDates));
  const first = [sourceDates[0], processedDates?.[0]].filter(Boolean).sort()[0];
  const last = [sourceDates.at(-1), processedDates?.at(-1)].filter(Boolean).sort().at(-1);
  const firstYear = Number(first.slice(0, 4));
  const lastYear = Number(last.slice(0, 4));
  const years = Array.from({ length: lastYear - firstYear + 1 }, (_, i) => firstYear + i);
  const highestCount = Math.max(...rows.flatMap((row) => [...row.counts.values()]));
  const heading = "Capture dates by year";
  const hint = [
    "Blue counts Sentinel-2 dates in the loaded archive, including supplemental captures.",
    processedDates && "Green counts dates with gap-filled maps.",
    "A full bar represents " + highestCount + (highestCount === 1 ? " date." : " dates."),
    "Individual maps can still have missing pixels.",
  ].filter(Boolean).join(" ");

  return <LayerHint className="layer-history" label={heading} hint={hint}>
    <div className="layer-history-heading">
      <strong>{heading}</strong>
      <span>{statusRange(first, last)}</span>
    </div>
    <div className="capture-history">
      <table aria-label="Capture dates in the loaded archive" style={{ "--year-count": years.length }}>
        <thead><tr>
          <th scope="col">Loaded maps</th>
          {years.map((year) => <th key={year} scope="col" aria-label={String(year)}>
            <span>{String(year).slice(0, 2)}</span>{String(year).slice(2)}
          </th>)}
        </tr></thead>
        <tbody>{rows.map(({ label, counts, total }) => <tr key={label}>
          <th scope="row">{label} <span>{total.toLocaleString("en-GB")}</span></th>
          {years.map((year) => {
            const count = counts.get(year) || 0;
            return <td key={year}>
              {count}
              <div aria-hidden="true"><span style={{ width: 100 * count / highestCount + "%" }} /></div>
            </td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
  </LayerHint>;
}

const dayNumber = (value) => typeof value === "string" ? Date.parse(value.slice(0, 10) + "T00:00:00Z") : NaN;

export function MapHistory({ history }) {
  if (!history) return null;
  if (history.sourceDates?.length || history.processedDates?.length) {
    return <CaptureHistory sourceDates={history.sourceDates} processedDates={history.processedDates} />;
  }
  const { from, through, frameCount, buildingDate, targetFrom, targetThrough, coverage, pilot } = history;
  const prepared = statusRange(from, through);
  const target = targetFrom || targetThrough ? statusRange(targetFrom || from, targetThrough || through) : "";
  const pilotDates = pilot && statusRange(pilot.start, pilot.through);
  if (!prepared && !target && !pilotDates) return null;
  const first = dayNumber(targetFrom || from);
  const last = dayNumber(targetThrough || through);
  const duration = last - first;
  const intervals = coverage?.length ? coverage : prepared ? [[from, through]] : [];
  const preparedSpans = duration > 0 ? intervals.flatMap(([low, high]) => {
    const start = Math.max(0, (dayNumber(low) - first) / duration);
    const end = Math.min(1, (dayNumber(high) - first) / duration);
    return end >= start ? [{ left: 100 * start + "%", width: Math.max(0, 100 * (end - start)) + "%" }] : [];
  }) : [];
  const built = statusDate(buildingDate);
  const heading = prepared ? "Prepared map history" : target ? "Target map history" : "Local pilot";
  const hint = [
    prepared && "The dates span the first and last maps in the viewer.",
    duration > 0 && "Green shows prepared time periods. Stripes show periods without recorded preparation.",
    frameCount > 0 && "The count includes all loaded maps, even those with missing pixels.",
    target && "The target is the requested date range.",
    built && "Built gives the date the archive was prepared.",
    pilotDates && "A pilot is a trial run saved separately from the published maps.",
  ].filter(Boolean).join(" ");
  return <LayerHint className="layer-history" label={heading} hint={hint}>
    <div className="layer-history-heading">
      <strong>{heading}</strong>
      <span>{prepared || target || pilotDates}</span>
    </div>
    {duration > 0 && <div className="layer-history-bar" aria-hidden="true">
      {preparedSpans.map((style, index) => <span key={index} style={style} />)}
    </div>}
    {(frameCount > 0 || built || (target && target !== prepared && prepared) || (pilotDates && (prepared || target))) && <p className="layer-history-summary">
      {[
        frameCount > 0 && frameCount.toLocaleString("en-GB") + (frameCount === 1 ? " map" : " maps"),
        built && "Built " + built,
        target && target !== prepared && prepared && "Target " + target,
        pilotDates && (prepared || target) && "Pilot saved on disk " + pilotDates,
      ].filter(Boolean).join(" · ")}
    </p>}
  </LayerHint>;
}
