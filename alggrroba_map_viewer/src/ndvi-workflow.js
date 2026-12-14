// A monthly run prepares daily HLS crops itself. The three-day map is a
// separate output, so only a live writer to the shared cache blocks a start.
export function otherBuild(source, series, pending) {
  const other = source === "monthly" ? "hls" : source === "hls" ? "monthly" : null;
  if (!other || pending === source || ["starting", "running"].includes(series?.[source]?.state)) return null;
  return pending === other || ["starting", "running"].includes(series?.[other]?.state) ? other : null;
}

// A failed attempt can outlive the lock that caused it.
export function seriesDetail(job, waitFor) {
  const conflict = job.detail?.match(/(Three-day HLS|Monthly NDVI) is already running\. Wait for it to finish/);
  if (!waitFor && conflict) return conflict[1] + " was running when this build was requested. You can retry now and reuse the saved HLS observations.";
  return job.detail || job.stage || "Start the build again to retry.";
}

export function seriesState(source, job) {
  // A server already open during the upgrade may return the stopped worker's
  // exit code. Honour its pause marker only for that particular attempt.
  if (source === "monthly" && job?.stage === "Monthly preparation paused" &&
      ["idle", "failed"].includes(job.state) && job.pausedProcessStarted > 0 &&
      Math.floor(job.pausedProcessStarted / 1e9) === Math.floor(Date.parse(job.lastAttemptAt) / 1000)) {
    return "paused";
  }
  return job?.state;
}

// The first available map in the refreshed archive provides the timeline for fire overlays.
export const wildfireBackgrounds = ["ndvi-monthly-fused", "ndvi-3day-hls", "ndvi"];

export const seriesLabels = {
  hls: { title: "NASA HLS · three-day NDVI", start: "Import and build HLS", load: "Load HLS maps" },
  monthly: { title: "Monthly NDVI since 2008", start: "Build monthly NDVI", load: "Load monthly NDVI" },
};

export function startLabel(source, job) {
  if (source === "monthly") {
    const state = seriesState(source, job);
    if (state === "paused") return "Resume monthly NDVI";
    if (state === "failed") return "Retry monthly NDVI";
    if (job?.revision) return "Update monthly NDVI";
  }
  return seriesLabels[source].start;
}

export const monthlySteps = [
  { title: "HLS + history", phases: ["baseline"] },
  { title: "Find gaps", phases: ["coverage"] },
  { title: "Add dates", phases: ["supplements"] },
  { title: "Check & build", phases: ["validation", "render"] },
];

export function monthlyStep(job) {
  if (job.state === "complete" && job.revision) return monthlySteps.length;
  return monthlySteps.findIndex((step) => step.phases.includes(job.workflowStep));
}

// The HLS build reports stage names instead of the monthly workflowStep.
export const threeDaySteps = [
  { title: "Grid & dates", stages: ["Preparing the study grid", "Finding HLS acquisitions"] },
  { title: "Daily NDVI", stages: ["Preparing HLS observations"] },
  { title: "Test gaps", stages: ["Validating short-gap estimates"] },
  { title: "Build maps", stages: ["Rendering three-day maps"] },
];

export function threeDayStep(job) {
  if (job.state === "complete" && job.revision) return threeDaySteps.length;
  if (job.state !== "running") return -1;
  return threeDaySteps.findIndex((step) => step.stages.includes(job.stage));
}
