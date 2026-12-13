// A monthly run prepares daily HLS crops itself. The three-day map is a
// separate output, so only a live writer to the shared cache blocks a start.
export function otherBuild(source, series, pending) {
  const other = source === "monthly" ? "hls" : source === "hls" ? "monthly" : null;
  if (!other || pending === source || ["starting", "running"].includes(series?.[source]?.state)) return null;
  return pending === other || ["starting", "running"].includes(series?.[other]?.state) ? other : null;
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

export const seriesLabels = {
  hls: { title: "NASA HLS · three-day NDVI", start: "Import and build HLS", load: "Load HLS maps" },
  monthly: { title: "Monthly NDVI since 2008", start: "Build monthly NDVI", load: "Load monthly NDVI" },
  saved: { title: "Three-day NDVI from saved Sentinel-2", start: "Build from saved maps", load: "Load saved three-day NDVI" },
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
