import React, { useContext, useEffect, useRef, useState } from "react";
import { MapImports } from "./map-imports.jsx";
import { api, defaults, jobs, modelWeights, number, readPreferences, size, storePreferences } from "./eco.js";
import { Inspector } from "./eco-chart.jsx";
import { RegionalPreparation } from "./regional-preparation.jsx";
import { noteLocation } from "./location-labels.js";

const panels = { overview: "Overview", indicators: "Indicators", model: "Tree model", review: "Review samples", prepare: "Preparation" };
const experimentKey = "algarroba.tree-models.v1";
const criteria = { canopy: "Tree cover", height: "Vegetation height", summer: "Summer persistence",
  amplitude: "Seasonal fluctuation", stability: "Multi-year stability" };

function TreeModel({ prepare, manifest }) {
  const [saved, setSaved] = useState(() => readPreferences(experimentKey));
  const experiments = saved.experiments || [];
  const [name, setName] = useState(saved.current || "");
  const selected = experiments.find(item => item.name === name);
  const published = manifest.eco?.weights || defaults;
  const [draft, setDraft] = useState(selected?.weights || published);
  const weights = modelWeights(draft);
  const [notice, setNotice] = useState("");
  const structural = weights.canopy > 0 || weights.height > 0;

  function edit(key, amount) {
    setDraft({ ...draft, [key]: amount });
    setNotice("");
  }
  function remember(current, list, status = "") {
    const next = { current, experiments: list };
    if (storePreferences(next, experimentKey)) {
      setSaved(next);
      setName(current);
      setNotice(status);
    } else setNotice("Browser storage unavailable. Changes are temporary.");
  }
  return <section className="eco-model">
    <div>
      <div className="eco-line">
        <select aria-label="Tree experiment" value={selected?.name || ""} onChange={event => {
          const key = event.target.value;
          setDraft(experiments.find(item => item.name === key)?.weights || published);
          remember(key, experiments);
        }}>
          <option value="">Current map settings</option>
          {experiments.map(item => <option key={item.name}>{item.name}</option>)}
        </select>
        <button onClick={() => { setDraft(defaults); setNotice("Provisional default weights"); setName(""); }}>Reset</button>
        <button className="eco-primary" disabled={!structural} onClick={() => prepare("trees", draft)}>Apply</button>
      </div>
      {Object.entries(criteria).map(([key, title]) => <div key={key} className="eco-weight">
        <label><input type="checkbox" checked={draft[key] > 0} onChange={event => edit(key, event.target.checked ? defaults[key] : 0)} />
          {title}</label>
        <input type="range" min="0" max="100" step="1" value={draft[key] || 0} aria-label={title + " weight"}
          onChange={event => edit(key, Number(event.target.value))} />
        <output>{number(weights[key], 1)}%</output>
      </div>)}
    </div>
    <div>
      <strong>Evidence score · 0 to 100</strong>
      <p>These are relative weights, normalized for comparison. The score is experimental. It measures support for trees, including orchards. Greenness can also come from shrubs.</p>
      <p>Apply opens a preparation preview. The current map stays available until you load the new results.</p>
      {!structural && <p className="eco-caution">Enable tree cover or height to calculate a score.</p>}
      <form className="eco-line" onSubmit={event => {
        event.preventDefault();
        const key = name.trim();
        if (!key) return;
        remember(key, [...experiments.filter(item => item.name !== key), { name: key, weights: draft }], "Saved in this browser.");
      }}>
        <input type="text" aria-label="Experiment name" value={name} placeholder="Experiment name" maxLength={70} onChange={event => { setName(event.target.value); setNotice(""); }} />
        <button type="submit" disabled={!name.trim() || !structural}>{selected ? "Update" : "Save"}</button>
        {selected && <button type="button" onClick={() => {
          remember("", experiments.filter(item => item !== selected), "Experiment removed.");
          setDraft(published);
        }}>Delete</button>}
      </form>
      {notice && <small role="status">{notice}</small>}
    </div>
  </section>;
}

const coverTypes = { tree: "Natural tree", orchard: "Cultivated tree", shrub: "Shrub", herb: "Herbaceous",
  bare: "Bare or sparse", mixed: "Mixed", uncertain: "Uncertain" };

function Review({ token, player }) {
  const [review, setReview] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [index, setIndex] = useState(0);
  const [label, setLabel] = useState("");
  const [confidence, setConfidence] = useState("medium");
  const [photo, setPhoto] = useState(null);
  const [loadedPhoto, setLoadedPhoto] = useState(null);
  const [missing, setMissing] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const samples = review?.samples ?? [];
  const sample = samples[index];
  const metrics = review?.metrics;
  useEffect(() => {
    const controller = new AbortController();
    api("samples", null, token, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setReview(result);
      setIndex(Math.max(0, result.samples.findIndex(item => !item.label)));
    }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [attempt]);
  useEffect(() => {
    setLabel(sample?.label ?? "");
    setConfidence(sample?.confidence ?? "medium");
    setMissing(false);
    setPhoto(null);
    setLoadedPhoto(null);
  }, [sample]);
  async function submit() {
    setBusy(true);
    setError("");
    try {
      const updated = await api("label", { id: sample.id, label, confidence }, token);
      setReview(updated);
      const next = updated.samples.findIndex((item, i) => i > index && !item.label);
      const fallback = updated.samples.findIndex(item => !item.label);
      if (next >= 0 || fallback >= 0) setIndex(next >= 0 ? next : fallback);
    } catch (reason) { setError(reason.message); }
    finally { setBusy(false); }
  }
  const stat = key => Number.isFinite(metrics[key]) ? number(metrics[key] * 100, 1) + "%" : "—";
  return <section className="eco-review">
    {error && <p className="eco-caution" role="alert">{error} <button onClick={() => { setAttempt(attempt + 1); setError(""); }}>Retry</button></p>}
    {!review && !error && <p role="status">Finding review locations…</p>}
    {review && !sample && <p>Prepare tree evidence to generate review locations.</p>}
    {sample && <>
      <div className="eco-sample-image">
        {missing ? <p>No matching photo for {sample.year}. Choose another sample until matching aerial imagery is available.</p>
          : photo === sample.id ? <img key={photo} src={"/api/eco/sample/" + encodeURIComponent(sample.id)} alt={"Dated aerial view of sample " + (index + 1)}
            onLoad={() => setLoadedPhoto(sample.id)} onError={() => setMissing(true)} />
          : <button onClick={() => setPhoto(sample.id)}>Load {sample.year} aerial photo</button>}
      </div>
      <div>
        <div className="eco-line">
          <button aria-label="Previous sample" disabled={busy || !index} onClick={() => setIndex(index - 1)}>‹</button>
          <strong>Sample {index + 1} / {samples.length}</strong>
          <button aria-label="Next sample" disabled={busy || index >= samples.length - 1} onClick={() => setIndex(index + 1)}>›</button>
          <button onClick={() => player?.bookmark([sample.lon, sample.lat], 16)}>Locate</button>
        </div>
        <p>Review the centre of the image. Uncached photos use a small download. Choose a class independently of the model.</p>
        <div className="eco-line">
          <select aria-label="Sample class" value={label} onChange={event => setLabel(event.target.value)}>
            <option value="">Select cover</option>
            {Object.entries(coverTypes).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </select>
          <select aria-label="Review confidence" value={confidence} onChange={event => setConfidence(event.target.value)}>
            {["high", "medium", "low"].map(key => <option key={key} value={key}>{key} confidence</option>)}
          </select>
          <button className="eco-primary" disabled={busy || !token || !label || missing || loadedPhoto !== sample.id} onClick={submit}>
            Save label
          </button>
        </div>
        {sample.label && <p>Saved · {coverTypes[sample.label]} · model score {number(sample.score)} · {sample.holdout ? "held out" : "development"}</p>}
      </div>
      {metrics && <div>
        <strong>{metrics.reviewed} reviewed · {sample.year} default model</strong>
        <p>Accuracy {stat("accuracy")} · Precision {stat("precision")} · Recall {stat("recall")}</p>
        <table><thead><tr><th>Reference</th><th>Tree call</th><th>Other call</th></tr></thead>
          <tbody><tr><th>Trees</th><td>{number(metrics.tp)}</td><td>{number(metrics.fn)}</td></tr>
          <tr><th>Other</th><td>{number(metrics.fp)}</td><td>{number(metrics.tn)}</td></tr></tbody>
        </table>
        <small>Tree calls use the default score ≥50, even during experiments. The table counts only medium and high confidence labels from held-out locations. This sample spans score bands and cannot estimate regional accuracy.</small>
      </div>}
    </>}
  </section>;
}

function Preparation({ notes, fire, preparation, token, loadMaps, manifest }) {
  const [selected, setSelected] = useState(preparation?.jobs ?? Object.keys(jobs));
  const [area, setArea] = useState("");
  const [preview, setPreview] = useState(null);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [pollKey, setPollKey] = useState(0);
  const places = [...notes.filter(item => item.geometry.type === "Polygon"), ...fire.features.filter(item =>
    item.geometry.type !== "Point" && (!manifest.regional || manifest.eco?.fires?.[item.id]))];
  const feature = places.find(item => String(item.id) === area);
  const running = ["running", "starting", "busy"].includes(status?.state);
  const body = { jobs: selected,
    ...(selected.includes("structure") && feature && { area: { type: "Feature", id: feature.id, geometry: feature.geometry, properties: { name: feature.properties.name } } }),
    ...(preparation?.weights && selected.includes("trees") && { weights: preparation.weights }) };
  const key = JSON.stringify(body);

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function check() {
      try {
        const response = await api("status", null, null, controller.signal);
        if (!controller.signal.aborted) { setStatus(response); timer = setTimeout(check, response.state === "running" ? 1500 : 8000); }
      } catch (reason) { if (!controller.signal.aborted) setError(reason.message); }
    }
    check();
    return () => { clearTimeout(timer); controller.abort(); };
  }, [pollKey, attempt]);
  useEffect(() => {
    setPreview(null);
    setError("");
    if (!selected.length || running || busy || !token) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api("preview", JSON.parse(key), token, controller.signal).then(data => {
        if (!controller.signal.aborted) setPreview({ ...data, key });
      }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    }, 250);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [key, running, token, attempt]);
  async function start() {
    setBusy(true);
    setError("");
    try {
      setStatus(await api("start", body, token));
      setPollKey(i => i + 1);
    } catch (reason) { setError(reason.message); }
    finally { setBusy(false); }
  }
  return <section className="eco-preparation">
    <fieldset disabled={running || busy}>
      <legend>What to prepare</legend>
      {manifest.regional && <p className="eco-caution">Original Andarax study. Open Regional data for additional areas.</p>}
      {manifest.regional?.dynamics && <small>Vegetation maps for added areas update automatically from regional monthly NDVI.</small>}
      {Object.entries(jobs).map(([id, name]) => <label key={id}>
        <input type="checkbox" checked={selected.includes(id)} onChange={event =>
          setSelected(event.target.checked ? [...selected, id] : selected.filter(item => item !== id))} />{name}
      </label>)}
      <label>Detail area
        <select disabled={!selected.includes("structure")} value={area} onChange={event => setArea(event.target.value)} aria-label="Preparation area">
          <option value="">{selected.includes("structure") ? "Both pilot sites" : "Applies to height surveys"}</option>
          {places.map(item => <option key={item.id} value={item.id}>
            {notes.includes(item) ? noteLocation(item).label :
              [item.properties.start, item.properties.name].filter(Boolean).join(" · ")}</option>)}
        </select>
      </label>
    </fieldset>
    <div>
      {error && <p className="eco-caution" role="alert">{error} <button onClick={() => setAttempt(i => i + 1)}>Retry</button></p>}
      {running || status?.state === "failed" || status?.state === "complete" ? <div className="eco-progress" data-state={status.state}>
        <strong>{status.stage || status.state}</strong>
        <p>{status.detail}</p>
        {running && <progress aria-label="Analysis preparation" max={status.total || 1} value={status.total ? status.done : undefined} />}
        {!running && status.state === "complete" && <button className="eco-primary" onClick={() => loadMaps([])}>Load results</button>}
      </div> : null}
      {!running && (!selected.length ? <p>Select at least one product.</p> : !preview && !error ? <p>Checking dependencies and storage…</p>
        : preview && <>
          <strong>Preparation preview</strong>
          <ol>{preview.steps?.map((step, index) => <li key={index}>{step}</li>)}</ol>
          {body.weights && <p>Experiment · {Object.entries(modelWeights(body.weights)).map(([k, v]) => criteria[k] + " " + number(v, 1) + "%").join(" · ")}</p>}
          {preview.blocked && <p className="eco-caution">{preview.blocked}</p>}
          <button type="button" className="eco-primary" onClick={start}
            disabled={busy || !token || !!preview.blocked || preview.key !== key || !status}>Confirm and prepare</button>
        </>)}
    </div>
    <div>
      <strong>Additional storage · {size(preview?.usedBytes ?? status?.usedBytes)} of {size(preview?.limitBytes ?? status?.limitBytes)}</strong>
      {preview && <p>Planning allowances · Download {size(preview.downloadBytes)} · Working space {size(preview.workingBytes)} · Retained {size(preview.retainedBytes)}. Cached inputs can reduce these amounts.</p>}
      {status?.sources?.map((source, i) => <p key={i}><b>{source.name}</b> · {source.state} {source.detail}</p>)}
      <small>Existing observations and results are reused where possible. Original NDVI updates remain in Map import.</small>
    </div>
  </section>;
}

export function AnalysisDock(props) {
  const { panel, showPanel, preparation } = props;
  const { status, loadMaps } = useContext(MapImports);
  const token = status?.token;
  const [height, setHeight] = useState(null);
  const grabber = useRef(null);
  useEffect(() => {
    const handle = grabber.current;
    if (!handle) return;
    const observer = new ResizeObserver(() => {
      handle.setAttribute("aria-valuenow", handle.parentElement.offsetHeight);
    });
    observer.observe(handle.parentElement);
    return () => observer.disconnect();
  }, [!!panel]);
  const [version, setVersion] = useState(0);
  const last = useRef(preparation);
  const resize = next => setHeight(Math.max(160, Math.min(window.innerHeight * .61, next)));
  useEffect(() => {
    if (last.current !== preparation) setVersion(v => v + 1);
    last.current = preparation;
  }, [preparation]);
  if (!panel) return null;
  return <section className="eco-dock" aria-label="Analysis" style={height ? { "--dock-height": height + "px" } : undefined}>
    <div className="eco-grabber" tabIndex={0} role="separator" aria-label="Resize analysis" aria-orientation="horizontal"
      ref={grabber} aria-valuemin={160} aria-valuemax={Math.ceil(window.innerHeight * .61)}
      onKeyDown={event => {
        if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
        event.preventDefault();
        resize(event.currentTarget.parentElement.getBoundingClientRect().height + (event.key === "ArrowDown" ? -24 : 24));
      }}
      onPointerDown={event => event.currentTarget.setPointerCapture(event.pointerId)}
      onPointerMove={event => {
        if (event.currentTarget.hasPointerCapture(event.pointerId)) resize(event.currentTarget.parentElement.getBoundingClientRect().bottom - event.clientY);
      }} />
    <div className="eco-dock-tabs">
      {Object.entries(panels).filter(([id]) => !["model","review"].includes(id) || ["model","review"].includes(panel))
        .map(([id, title]) => <button key={id} type="button"
        aria-pressed={id === panel} onClick={() => showPanel(id)}>{title}</button>)}
      {props.manifest.regional && <button type="button" aria-pressed={panel === "regional"}
        onClick={() => showPanel("regional")}>Regional data</button>}
      <button aria-label="Close analysis" onClick={() => showPanel("")}>×</button>
    </div>
    <div className="eco-content" key={panel === "indicators" ? "overview" : panel}>
      {panel === "model" ? <TreeModel {...props} /> : panel === "review" ? <Review {...props} token={token} />
        : panel === "regional" ? <RegionalPreparation key={version} {...props} token={token} loadMaps={loadMaps} />
        : panel === "prepare" ? <Preparation key={version} {...props} token={token} loadMaps={loadMaps} />
        : <Inspector {...props} token={token} />}
    </div>
  </section>;
}
