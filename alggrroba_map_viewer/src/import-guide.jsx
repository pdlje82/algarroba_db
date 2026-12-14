import React, { useContext } from "react";
import { MapImports } from "./map-imports.jsx";
import { terms, hintTerms } from "./terms.jsx";

const links = {
  ndvi: ["extraNdvi"],
  extraNdvi: ["ndvi"],
  gapFill: ["ndvi", "extraNdvi"],
  saved: ["ndvi", "extraNdvi", "wildfires"],
  wildfires: ["ndvi"],
  monthly: ["hls", "ndvi", "wildfires"],
  hls: ["monthly"],
};

const linkLabels = {
  ndvi: "View NDVI source",
  extraNdvi: "View extra dates",
  wildfires: "View Landsat history",
  hls: "View HLS import",
  monthly: "View monthly build",
};

// These links only navigate. The raw NDVI product belongs to the shared batch,
// even if a different product is currently importing.
export function SourceLinks({ source, waitFor }) {
  const { status, openStatus } = useContext(MapImports);
  const destinations = links[source].filter((id) => {
    if (id === waitFor) return false;
    if (id === "ndvi") return status.productGroups?.some(({ items }) => items.some((item) => item.id === "ndvi"));
    return status[id] || status.ndviSeries?.[id];
  });
  if (!destinations.length) return null;
  return <div className="import-source-links" role="group" aria-label="Related imports">
    {destinations.map((id) => <button key={id} type="button"
      onClick={() => openStatus(id)}>
      <span className="source-link-label">{hintTerms(linkLabels[id])}</span><span aria-hidden="true">›</span>
    </button>)}
  </div>;
}

const guides = {
  ndvi: {
    title: "How the Sentinel-2 import works",
    steps: [
      "Check two windows per week from 2017. For each usable window, save one capture from Copernicus Sentinel-2 Level-2A via Element 84 Earth Search.",
      "Use the red and near-infrared bands to calculate NDVI at 10 m. Clouds, shadows and missing coverage leave blank pixels.",
      "Where extra dates are available, they add clear pixels to this same layer. Saved dates count distinct captures. Progress counts windows checked, including empty ones.",
      "Load the original maps to view them. Rebuild derived timelines separately to include new dates.",
    ],
  },
  selected: {
    title: "How layer imports work",
    steps: [
      "Choose products under Layers to import. Each weather package includes rainfall and both temperature extremes. Changes during a run apply to the next import.",
      "For Sentinel-2, the viewer checks two windows per week and saves up to one capture per window. Clouds and partial coverage can leave gaps. Other products follow their own survey dates.",
      "Load new maps to display saved products. Rebuild derived timelines separately to include new observations.",
    ],
  },
  extraNdvi: {
    title: "How extra dates are selected",
    steps: [
      "Check other Copernicus Sentinel-2 dates in each window against the regular capture. The viewer reads scene quality from Element 84 Earth Search first.",
      "Save dates that add clear pixels to Greenness · NDVI. Rebuild the timelines that use these captures to include the new dates.",
      "Screen USGS Landsat through Microsoft Planetary Computer for remaining gaps. The CSV and gap map show opportunities only. This step adds no Landsat images to the timeline.",
    ],
  },
  gapFill: {
    title: "How gaps are filled",
    steps: [
      "Start with the closest clear Sentinel-2 pixels within 45 days of the first date, including later dates. Below 99.5% coverage the build may fetch extra imagery from Element 84 Earth Search.",
      "For each later capture, replace clear pixels and carry the last known value through gaps. Pixels with no observation stay blank. Carried values can be older than 45 days.",
      "Load the rebuilt maps and turn on Show observation age to check how recent the pixels are before interpreting a change.",
    ],
  },
  wildfires: {
    title: "How fire history is prepared",
    steps: [
      "Collect mapped fire records from REDIAM and Copernicus EMS / EFFIS. The overlay uses each event’s recorded date and location.",
      "Build monthly medians of clear USGS Landsat observations from Microsoft Planetary Computer for 2008–2016. Gaps stay blank. These months extend the saved Sentinel-2 series when its grid and dates match.",
      "Compare clear observations before and after each fire where possible. From 2017, comparisons can also use saved Sentinel-2 captures. Load wildfire maps to see the results.",
    ],
  },
};

export function ImportGuide({ source }) {
  const { title, steps } = guides[source];
  return <div className="series-workflow">
    {links[source] && <SourceLinks source={source} />}
    <details className="import-details import-guide">
      <summary>{hintTerms(title)}</summary>
      <ol>{steps.map((text) => <li key={text}>{terms(text)}</li>)}</ol>
    </details>
  </div>;
}
