import React, { useEffect, useState } from "react";
import "./analysis-progress.css";

export { analysisRequest } from "./analysis-request.js";

export function AnalysisProgress({progress, label = "Reading observations", cancel}) {
  const [mounted] = useState(Date.now);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const clock = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(clock);
  }, []);
  const elapsed = Math.max(0, Math.floor((now - (progress?.startedAt ?? mounted)) / 1000));
  const {done, total, unit} = progress || {};
  const measured = Number.isFinite(total) && total > 0 && Number.isFinite(done) && done >= 0;
  const title = progress?.label || label;
  return <div className="analysis-progress">
    <div>
      <strong role="status">{title}</strong>
      <span>{measured && <>{done.toLocaleString("en-GB")} of {total.toLocaleString("en-GB")} {unit} · </>}
        {elapsed >= 60 && Math.floor(elapsed/60) + "m "}{elapsed%60}s elapsed</span>
      {cancel && <button type="button" onClick={cancel} aria-label="Cancel analysis">Cancel</button>}
    </div>
    <progress aria-label={title} max={measured ? total : 1} value={measured ? done : undefined} />
  </div>;
}
