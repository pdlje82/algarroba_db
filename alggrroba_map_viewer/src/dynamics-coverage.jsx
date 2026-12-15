import React from "react";
import { dynamicsFrameText, dynamicsRule } from "./regional-dynamics.js";
import "./dynamics-coverage.css";

const annualCaption = info => info?.complete ? "All areas prepared" :
  info?.provisional ? "Provisional" : info?.blocks ? "Partial area" : "Original only";

export function DynamicsGuide({layer, frame}) {
  const { extended, previewOnly, provisional } = layer.dynamicsScope;
  const byYear = new Map(layer.frames.map(f => [+f.captured.slice(0, 4), f]));
  const first = Math.min(...byYear.keys()), last = Math.max(...byYear.keys());
  const years = byYear.size ? Array.from({length: last - first + 1}, (_, i) => first + i) : [];
  return <section className="dynamics-coverage" aria-label="Regional vegetation coverage">
    <strong>{frame ? frame.captured.slice(0,4) + " · " + dynamicsFrameText(layer, frame)
      : extended ? extended + (extended === 1 ? " map" : " maps") + " with added areas"
      : previewOnly ? "Preview only" : layer.outside || !layer.frames.length ? "Waiting for regional maps" : "Original area only"}</strong>
    {years.length > 1 && <div className="dynamics-years" role="group"
      aria-label={"Prepared map history, " + first + "–" + last + ", " + byYear.size + " maps"}>
      {years.map(year => {
        const f = byYear.get(year);
        const info = f?.regionalDynamics;
        const label = year + " · " + (f ? annualCaption(info) : "Unavailable");
        return <span key={year} aria-label={label} title={label} role="img"
          data-active={!!f && frame?.captured === f.captured} data-state={!f ? "empty" : info?.complete ? "ready" :
            info?.provisional ? "provisional" : info?.blocks ? "partial" : "original"} />;
      })}
    </div>}
    {years.length > 1 && <small>{first}–{last} · {byYear.size} maps{!layer.outside && " · Grey original"} · Blue partial{provisional && " · Gold provisional"} · Green all areas</small>}
    <p>{previewOnly ? "Neighbouring preview municipalities are outside the approved data area."
      : <>Saved monthly NDVI updates these maps automatically. {dynamicsRule(layer.id)}</>}</p>
  </section>;
}

export function DynamicsProgress({status, selected}) {
  if (selected && status?.state === "waiting") return <small>{status.detail}</small>;
  if (!status || !["running", "error", "failed"].includes(status.state)) return null;
  if (status.state !== "running") return <small className="dynamics-error" role="alert">
    Vegetation maps · {status.error || status.detail || "Preparation paused"} {status.error && status.detail}</small>;
  const { done, total, detail } = status;
  return <div className="dynamics-progress" aria-label="Preparing vegetation maps">
    <strong>Preparing vegetation maps</strong>
    <progress aria-label="Vegetation blocks prepared" max={total || 1} value={total && done < total ? done : undefined}/>
    <small>{total > 0 && done < total && <>{done} of {total} eligible blocks · </>}{detail || "Reading saved monthly maps"}</small>
  </div>;
}

export function DynamicsInventory({region, layer, frame}) {
  const info = frame?.regionalDynamics;
  const mapped = new Set(info?.municipalities || []);
  return <>
    <small>{dynamicsFrameText(layer, frame)}</small>
    <details className="region-inventory">
      <summary>{layer.title}{frame?.captured && " · " + frame.captured.slice(0,4)}</summary>
      <p>{dynamicsRule(layer.id)} An added area can cover part of a municipality. Provisional maps may change after validation.</p>
      <div>{region.municipalities.map(m => {
        const label = m.proposed === false ? "Preview" : m.area <= m.overlap ? "Original" :
          mapped.has(m.id) ? "Added data" : m.overlap ? "Original only" : "No map";
        return <div key={m.id}><span>{m.name}</span><small>{label}</small></div>;
      })}</div>
    </details>
  </>;
}
