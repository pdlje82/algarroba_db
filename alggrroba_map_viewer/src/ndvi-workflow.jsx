import React, { useContext } from "react";
import { MapImports } from "./map-imports.jsx";
import { monthlyStep, monthlySteps, otherBuild, seriesState, startLabel } from "./ndvi-workflow.js";
import "./ndvi-workflow.css";

const numbers = new Intl.NumberFormat();

function MonthlyPlan({ plan }) {
  const rows = [
    ["HLS dates reused from disk", plan.hlsReused],
    ["HLS dates newly processed", plan.hlsPrepared],
    ["HLS dates with clear pixels", plan.hlsDates],
    ["Landsat 5/7 dates through 2016", plan.historicalDates],
    ["Original observations reused locally", plan.localDates],
    ["Months needing more coverage", plan.sparseMonths, plan.months],
    ["Sentinel-2 checks selected", plan.sentinelSelected],
    ["Sentinel-2 checks skipped", plan.sentinelSkipped],
    ["Extra Landsat checks selected", plan.landsatSelected],
    ["Extra Landsat checks skipped", plan.landsatSkipped],
    ["Selected for calibration", plan.calibrationDates],
  ];
  return <details className="import-details monthly-plan">
    <summary>Reuse and download plan{Number.isInteger(plan.hlsDates) && " · " + numbers.format(plan.hlsDates) + " HLS dates"}</summary>
    <dl>{rows.filter(([, count]) => Number.isInteger(count)).map(([label, count, total]) => (
      <div key={label}>
        <dt>{label}</dt>
        <dd>{numbers.format(count)}{Number.isInteger(total) && " / " + numbers.format(total)}</dd>
      </div>
    ))}</dl>
    <p>Cloudy dates may have no clear pixels. Each selected check covers one date and sensor, including checks for calibration. A date may need several files.</p>
  </details>;
}

function MonthlyWorkflow({ job }) {
  const position = monthlyStep(job);
  return <>
    <ol className="monthly-steps" aria-label="Monthly build sequence">
      {monthlySteps.map(({ title }, index) => {
        const current = index === position && job.state === "running";
        return <li key={title} aria-current={current ? "step" : undefined} data-done={index < position}>
          <span>{index < position ? "✓" : index + 1}</span> {title}
        </li>;
      })}
    </ol>
    {job.plan && <MonthlyPlan plan={job.plan} />}
    <details className="import-details monthly-guide">
      <summary>How the monthly build works</summary>
      <ol>
        <li>Reuse saved daily HLS crops and fetch missing data from NASA Earthdata back to April 2013. USGS Landsat 5/7 extends the series to 2008.</li>
        <li>Check for missing coverage in the whole region and in previously omitted areas. Look for more data if either is at least 1% empty, or at least 10% of the region has fewer than two clear dates.</li>
        <li>Use saved originals first. For sparse months, check up to two extra dates per sensor. A small sample of overlapping dates helps check sensor differences. Landsat comes from Microsoft Planetary Computer and Sentinel-2 from Element 84 Earth Search.</li>
        <li>Combine clear dates, test gap estimates and build one map per completed month. Select <strong>Load monthly NDVI</strong> when the maps are ready.</li>
      </ol>
    </details>
  </>;
}

export function SeriesWorkflow({ source, job, dismiss }) {
  const { status, pendingJob, openStatus } = useContext(MapImports);
  if (!["monthly", "hls"].includes(source)) return null;
  const waitFor = otherBuild(source, status?.ndviSeries, pendingJob);
  const monthly = source === "monthly";
  const paused = seriesState(source, job) === "paused";
  const other = monthly ? "three-day HLS import" : "monthly build";
  const instructions = job.revision
    ? "You can update these maps after the " + other + " finishes."
    : "When the " + other + " finishes, select " + startLabel(source, job) + ".";
  return <div className="series-workflow">
    {waitFor && <div className="series-wait">
      <p>Both jobs share daily HLS data. {instructions}</p>
      <button type="button" onClick={() => {
        dismiss?.();
        openStatus(waitFor);
      }}>{monthly ? "View HLS progress" : "View monthly progress"}</button>
    </div>}
    {monthly ? <>
      {paused && <p>Paused. Completed observations are saved for reuse.</p>}
      <p>One map per completed month since January 2008. This build reuses daily HLS observations and fetches missing inputs. The twice-weekly import and three-day maps are optional.</p>
      <MonthlyWorkflow job={job} />
    </> : <p>Use this build for three-day playback. Monthly NDVI can reuse the daily observations without loading these maps.</p>}
  </div>;
}
