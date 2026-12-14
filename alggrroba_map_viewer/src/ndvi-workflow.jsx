import React, { useContext } from "react";
import { MapImports } from "./map-imports.jsx";
import { SourceLinks } from "./import-guide.jsx";
import { monthlyStep, monthlySteps, otherBuild, seriesLabels, seriesState, startLabel, threeDayStep, threeDaySteps } from "./ndvi-workflow.js";
import "./ndvi-workflow.css";
import { terms, hintTerms } from "./terms.jsx";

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
    <summary>Reuse and download plan{Number.isInteger(plan.hlsDates) && hintTerms(" · " + numbers.format(plan.hlsDates) + " HLS dates")}</summary>
    <dl>{rows.filter(([, count]) => Number.isInteger(count)).map(([label, count, total]) => (
      <div key={label}>
        <dt>{terms(label)}</dt>
        <dd>{numbers.format(count)}{Number.isInteger(total) && " / " + numbers.format(total)}</dd>
      </div>
    ))}</dl>
    <p>Cloudy dates may have no clear pixels. Each selected check covers one date and sensor, including checks for calibration. A date may need several files.</p>
  </details>;
}

function BuildSteps({ source, job }) {
  const monthly = source === "monthly";
  const [steps, position] = monthly ? [monthlySteps, monthlyStep(job)] : [threeDaySteps, threeDayStep(job)];
  const label = monthly ? "Monthly" : source === "saved" ? "Saved Sentinel-2" : "HLS";
  return <ol className="monthly-steps" aria-label={label + " build sequence"}>
    {steps.map(({ title }, index) => {
      const current = index === position && job.state === "running";
      return <li key={title} aria-current={current ? "step" : undefined} data-done={index < position}>
        <span>{index < position ? "✓" : index + 1}</span> {terms(title)}
      </li>;
    })}
  </ol>;
}

function MonthlyWorkflow({ job }) {
  return <>
    <BuildSteps source="monthly" job={job} />
    {job.plan && <MonthlyPlan plan={job.plan} />}
    <details className="import-details monthly-guide">
      <summary>How the monthly build works</summary>
      <ol>
        <li>{terms("Reuse daily HLS observations and fetch missing dates from NASA Earthdata back to April 2013. USGS Landsat 5/7 extends the series to 2008.")} This build can reuse original Landsat imagery saved by the wildfire import.</li>
        <li>Check for missing coverage in the whole region and in previously omitted areas. Look for more data if either is at least 1% empty, or at least 10% of the region has fewer than two clear dates.</li>
        <li>Use saved originals first. For sparse months, check up to two extra dates per sensor. A small sample of overlapping dates helps check sensor differences. Landsat comes from Microsoft Planetary Computer and Sentinel-2 from Element 84 Earth Search.</li>
        <li>Combine clear dates and test gap estimates. Where fire perimeters are available, estimates cannot bridge a recorded fire. Select <strong>{terms("Load monthly NDVI")}</strong> when the maps are ready.</li>
      </ol>
    </details>
  </>;
}

function ThreeDayGuide({ source }) {
  const hls = source === "hls";
  return <details className="import-details import-guide">
    <summary>{hintTerms(hls ? "How the HLS build works" : "How the saved Sentinel-2 build works")}</summary>
    <ol>
      {hls ? <>
        <li>{terms("Find NASA HLS v2.0 Landsat (L30) and Sentinel-2 (S30) acquisitions over the study area.")} This import runs independently of the twice-weekly Sentinel-2 import.</li>
        <li>Reuse saved daily observations. For missing dates, mask poor-quality pixels and calculate {terms("NDVI")} from red and near-infrared reflectance on the 30 m grid.</li>
      </> : <>
        <li>Read the original Greenness · {terms("NDVI")} captures from Copernicus Sentinel-2, including any extra dates saved from Element 84 Earth Search. Rebuild to include new captures.</li>
        <li>Average clear 10 m pixels into 30 m cells. At least six of the nine pixels must be clear. Earlier Landsat months from the wildfire import can extend playback back to 2008.</li>
      </>}
      <li>Hide a sample of clear observations and compare them with estimates to measure typical errors.</li>
      <li>Take the median of clear dates in each three-day window. Fill gaps only between clear observations at most 28 days apart. Other gaps stay blank. Select <strong>{terms(seriesLabels[source].load)}</strong> to view the result.</li>
    </ol>
  </details>;
}

export function SeriesWorkflow({ source, job, dismiss }) {
  const { status, pendingJob, openStatus } = useContext(MapImports);
  if (source === "saved" && dismiss) return null;
  const waitFor = otherBuild(source, status?.ndviSeries, pendingJob);
  const monthly = source === "monthly";
  const paused = seriesState(source, job) === "paused";
  const other = monthly ? "three-day HLS import" : "monthly build";
  const instructions = job.revision
    ? "You can update these maps after the " + other + " finishes."
    : "When the " + other + " finishes, select " + startLabel(source, job) + ".";
  return <div className="series-workflow">
    {waitFor && <div className="series-wait">
      <p>{terms("Both jobs share daily HLS data. " + instructions)}</p>
      <button type="button" onClick={() => {
        dismiss?.();
        openStatus(waitFor);
      }}>{hintTerms(monthly ? "View HLS progress" : "View monthly progress")}</button>
    </div>}
    {monthly && paused && <p>Paused. Completed observations are saved for reuse.</p>}
    {monthly ? <p>One map per completed month since January 2008. This build reuses daily {terms("HLS")} observations and fetches missing inputs. The twice-weekly import and three-day maps are optional.</p>
      : source === "hls" ? <p>Three-day maps from {terms("NASA")} Harmonized Landsat and Sentinel-2 via {job.earthdata
        ? terms("NASA Earthdata (LP DAAC) from 2017") : "the Microsoft Planetary Computer public mirror from 2020"}. The monthly build shares the daily observations and can run separately.</p>
      : <p>Three-day maps from saved Sentinel-2 captures since 2017. This build runs offline. {job.sourceCaptures === 0 && terms("Import Greenness · NDVI first.")}</p>}
    {!dismiss && <SourceLinks source={source} waitFor={waitFor} />}
    {monthly ? <MonthlyWorkflow job={job} /> : !dismiss && <>
      <BuildSteps source={source} job={job} />
      <ThreeDayGuide source={source} />
    </>}
  </div>;
}
