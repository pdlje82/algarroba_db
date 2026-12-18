import React, { useContext, useEffect, useRef, useState } from "react";
import { MapImports } from "./map-imports.jsx";
import { ReadingGuide } from "./reading-guide.jsx";
import { api, jobs, modelWeights, number, size } from "./eco.js";
import { calculationFor, historicalTreeEvidence, treeEvidence } from "./calculated-layers.js";
import { CalculatedLayerEditor } from "./calculated-layer-editor.jsx";
import { Height2014Status, HistoricalSourceStatus, TreeSourceStatus } from "./tree-source-status.jsx";
import { Inspector } from "./eco-chart.jsx";
import { RegionalPreparation } from "./regional-preparation.jsx";
import { MainlandProducts } from "./regional-base.jsx";
import { noteLocation } from "./location-labels.js";

import { LocalFog } from "./fog-local.jsx";
import { LocalTerrain } from "./lidar-local.jsx";
import { FogProfile } from "./fog-profile.jsx";
import { AtmosphereProfile } from "./atmosphere-profile.jsx";
import { AnalysisFields, initialField } from "./analysis-fields.jsx";
import { ResultControls } from "./result-controls.jsx";
import { Icon } from "./eco-sidebar.jsx";
import "./analysis-fields.css";

const panels = { fields:"Browse by field", results:"Result layers", overview: "Time series", atmosphere:"Weather profile", fog: "Fog profile", fogLocal:"Local fog", lidar:"Local terrain", indicators: "Indicators", fires: "Wildfires", model: "Edit model",
  review: "Review samples", prepare: "Preparation", regional: "Regional data", mainland:"Shared maps" };

const families = [["overview","indicators"],["fog","fogLocal","atmosphere"],["lidar"],["fires"],
  ["model","review"],["prepare","regional","mainland"]];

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
        <ReadingGuide title="the review table" sections={[
          ["Read across a row","Your labels define the rows. The model calls define the columns. The diagonal counts agreements. A reference tree in the Other column is a missed tree."],
          ["Read the percentages","Accuracy counts all agreements. Precision asks how many tree calls were labelled trees. Recall asks how many labelled trees the model found. Only the reviewed test sample contributes."],
        ]}/>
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
  // The historical model has an independent archive. Its weights must
  // never reach the 10 m model, including after a source-only refresh.
  const historical = selected.includes(historicalTreeEvidence.job);
  const [separateJob, setSeparateJob] = useState(null);
  const [includeCopernicus, setIncludeCopernicus] = useState(false);
  const model = historical ? historicalTreeEvidence : treeEvidence;
  const [area, setArea] = useState("");
  const [checked, setPreview] = useState(null);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [pollKey, setPollKey] = useState(0);
  const places = [...notes.filter(item => item.geometry.type === "Polygon"), ...fire.features.filter(item =>
    item.geometry.type !== "Point" && (!manifest.regional || manifest.eco?.fires?.[item.id]))];
  const feature = places.find(item => String(item.id) === area);
  const running = ["running", "starting", "busy"].includes(status?.state);
  const height2014 = status?.treeSources?.height2014;
  const fireBatch = manifest.regional && status?.fireBatch?.total > 0 ? status.fireBatch : null;
  const heightOnly = separateJob === "height2014";
  const firesOnly = !!fireBatch && separateJob === "fireComparisons";
  const canRefreshRain = manifest.regional && status?.regionalRain;
  const regionalRainOnly = !!canRefreshRain && separateJob === "regionalRain";
  const canCheckHistory = manifest.regional && status?.historyInputs;
  const historyInputsOnly = !!canCheckHistory && separateJob === "historyInputs";
  const standalone = heightOnly || firesOnly || regionalRainOnly || historyInputsOnly;
  const sameProduct = standalone ? status?.jobs?.includes(separateJob) :
    !status?.jobs?.some(id => ["landsatRepair", "regionalOsm", "regionalRain", "height2014", "fireComparisons", "historyInputs", "era5Inputs"].includes(id)) &&
    Boolean(status?.jobs?.includes(historicalTreeEvidence.job)) === historical;
  // These jobs run on their own. Keep the regular selections and model draft intact.
  const body = standalone ? { jobs: [separateJob] } : { jobs: selected,
    ...(historical && includeCopernicus && {includeCopernicus: true}),
    ...(selected.includes("structure") && feature && { area: { type: "Feature", id: feature.id, geometry: feature.geometry, properties: { name: feature.properties.name } } }),
    ...(selected.includes(model.job) && (preparation?.jobs?.includes(model.job) && preparation.weights
      ? {weights: preparation.weights, requireAll: preparation.requireAll}
      : model.published(manifest))) };
  const key = JSON.stringify(body);
  const preview = checked?.key === key ? checked : null;

  useEffect(() => {
    if (running && canCheckHistory && status.jobs?.includes("historyInputs")) {
      setSeparateJob("historyInputs");
    } else if (!historical && running && fireBatch && status.jobs?.includes("fireComparisons")) {
      setSeparateJob("fireComparisons");
    } else if (!historical && running && canRefreshRain && status.jobs?.includes("regionalRain")) {
      setSeparateJob("regionalRain");
    }
  }, [historical, running, fireBatch, canRefreshRain, canCheckHistory, status]);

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
    if (!body.jobs.length || running || busy || !token) return;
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
  const historyDownload = canCheckHistory && <label>
    <input type="checkbox" checked={historyInputsOnly} disabled={running || busy}
      onChange={event => setSeparateJob(event.target.checked ? "historyInputs" : null)} />
    Historical tree inputs only · 30 m mainland
  </label>;
  const historyExplanation = <p>Check forest cover and height from 2008. Download missing observations and use any
    saved Copernicus tiles. Both tree scores stay unchanged until you recalculate them.</p>;
  return <section className="eco-preparation">
    {historical ? <fieldset>
      <legend>Historical tree evidence · 30 m</legend>
      {historyDownload}
      {historyInputsOnly ? historyExplanation : <>
      <p>Prepare the score and quality maps for all eligible years across the approved mainland.</p>
      <label>Tree cover sources
        <select value={includeCopernicus ? "cdse" : "local"} disabled={running || busy}
          onChange={event => setIncludeCopernicus(event.target.value === "cdse")}>
          <option value="local">Use saved inputs only</option>
          <option value="cdse">Also download Copernicus cover from 2018</option>
        </select>
      </label>
      <small>The 10 m maps and their settings stay unchanged.</small>
      </>}
      <HistoricalSourceStatus status={status} />
    </fieldset> : <fieldset disabled={running || busy}>
      <legend>What to prepare</legend>
      {manifest.regional && (height2014 || heightOnly) && <>
        <label><input type="checkbox" checked={heightOnly}
          onChange={event => setSeparateJob(event.target.checked ? "height2014" : null)} />
          Download 2014–15 mainland heights only</label>
        <small><Height2014Status source={height2014} /></small>
      </>}
      {fireBatch && <>
        <label><input type="checkbox" checked={firesOnly}
          onChange={event => setSeparateJob(event.target.checked ? "fireComparisons" : null)} />
          Wildfire comparisons only · all approved municipalities</label>
        <small>{number(fireBatch.ready)} of {number(fireBatch.total)} ready · {number(fireBatch.remaining)} to check
          {fireBatch.sourceGaps?.length > 0 && " · " + number(fireBatch.sourceGaps.length) + " without a matching satellite"}</small>
        {fireBatch.sourceGaps?.length > 0 && <details className="eco-caution">
          <summary>Why some fires have no comparison</summary>
          {fireBatch.sourceGaps.map(({id, name, detail}) => <p key={id}><b>{name}</b> · {detail}</p>)}
          <p>These fires stay on the map. If the saved catalogue gains matching imagery, they return to the preparation list.</p>
        </details>}
      </>}
      {canRefreshRain && <>
        <label><input type="checkbox" checked={regionalRainOnly}
          onChange={event => setSeparateJob(event.target.checked ? "regionalRain" : null)} />
          Rainfall only · all approved municipalities</label>
        <small>{manifest.regional.rainfall?.end ? "Saved through " + manifest.regional.rainfall.end : "Daily records from 1961"} · Can run during satellite imports</small>
      </>}
      {historyDownload}
      {historyInputsOnly ? <>
        {historyExplanation}
        <HistoricalSourceStatus status={status} />
      </> : regionalRainOnly ? <>
        <p>Update daily rainfall and all derived rainfall maps for the full region, including inactive municipalities.
          The current selection and satellite downloads stay unchanged.</p>
      </> : firesOnly ? <>
        <p>Prepare before and after maps for every dated fire perimeter across all approved municipalities,
          including inactive ones. Fires mapped only as points are excluded.</p>
        <p>{number(fireBatch.reused)} original comparisons already cover the full fire perimeter.
          Saved matches are reused. Clouds or missing observations can prevent a comparison.</p>
      </> : heightOnly ? <>
        <p>Optional IGN airborne laser survey for the 2014 map. This saves the input and keeps the current maps unchanged.</p>
        <p>After downloading, recalculate Tree evidence · 10 m and choose Load results. Only cells with a usable height can be scored in 2014.</p>
        {height2014?.state === "complete" && <button type="button" onClick={() => {
          setSeparateJob(null);
          setSelected([treeEvidence.job]);
        }}>Review 10 m recalculation</button>}
      </> : <>
        {manifest.regional && <p className="eco-caution">{preview?.treeRegional
          ? "Tree evidence includes saved mainland inputs. Use Regional data for rainfall and greenness outside Andarax."
          : selected.includes("structure") && status?.treeSources?.copernicusYears
            ? "Canopy surveys can add mainland tree cover. Open Regional data for rainfall and greenness outside Andarax."
            : "Original Andarax study. Open Regional data for additional areas."}</p>}
        {manifest.regional?.dynamics && <small>Vegetation maps for added areas update automatically from regional monthly NDVI.</small>}
        {Object.entries(jobs).map(([id, name]) => <label key={id}>
          <input type="checkbox" checked={selected.includes(id)} onChange={event =>
            setSelected(event.target.checked ? [...selected, id] : selected.filter(item => item !== id))} />{name}
        </label>)}
        {manifest.regional && selected.includes("structure") && status?.treeSources?.copernicusYears &&
          <small>To check for later 10 m tree cover, save a current Copernicus Data Space token in
            {" "}<code>%LOCALAPPDATA%\Algarroba\copernicus-token.txt</code> before preparing surveys.
            The detail area applies to height. Include <b>Tree evidence · 10 m</b> to recalculate mainland scores.</small>}
        <label>Detail area
          <select disabled={!selected.includes("structure")} value={area} onChange={event => setArea(event.target.value)} aria-label="Preparation area">
            <option value="">{selected.includes("structure") ? "Both pilot sites" : "Applies to height surveys"}</option>
            {places.map(item => <option key={item.id} value={item.id}>
              {notes.includes(item) ? noteLocation(item).label :
                [item.properties.start, item.properties.name].filter(Boolean).join(" · ")}</option>)}
          </select>
        </label>
        {manifest.eco?.history && <small>To recalculate historical scores, open the 30 m layer in Vegetation and choose Edit model.</small>}
      </>}
    </fieldset>}
    <div>
      {error && <p className="eco-caution" role="alert">{error} <button onClick={() => setAttempt(i => i + 1)}>Retry</button></p>}
      {running || (sameProduct && ["failed", "partial", "complete"].includes(status?.state)) ? <div className="eco-progress" data-state={status.state}>
        {!sameProduct && <small>Another preparation is running</small>}
        <strong>{status.stage || status.state}</strong>
        <p>{status.detail}</p>
        {firesOnly && sameProduct && status.total > 0 && <p role="status">{number(status.done ?? 0)} of {number(status.total)} checked</p>}
        {running && <progress aria-label="Analysis preparation" max={status.total || 1} value={status.total ? status.done : undefined} />}
        {historyInputsOnly && sameProduct && !running && status.historyYears?.length > 0 &&
          <button type="button" className="eco-primary" onClick={() => {
            setSeparateJob(null);
            setSelected([historicalTreeEvidence.job]);
          }}>Review 30 m recalculation</button>}
        {!heightOnly && !historyInputsOnly && !running && ["partial", "complete"].includes(status.state) &&
          <button className="eco-primary" onClick={() => loadMaps(historical ? [model.id] : [])}>Load results</button>}
      </div> : null}
      {!running && (!body.jobs.length ? <p>Select at least one product.</p> : !preview && !error ? <p>Checking dependencies and storage…</p>
        : preview && <>
          <strong>Preparation preview</strong>
          <ol>{preview.steps?.map((step, index) => <li key={index}>{step}</li>)}</ol>
          {body.weights && <p>Experiment · {Object.entries(modelWeights(body.weights)).map(([k, v]) =>
            model.inputs.find(input => input.key === k).title + " " + number(v, 1) + "%").join(" · ")}</p>}
          {body.weights && <p>{body.requireAll ? "All selected inputs required at each pixel" : "Rescale over available inputs"}
            {preview.treeYears?.length > 0 && " · Matching years "+preview.treeYears.join(", ")}</p>}
          {!historical && body.weights && (!body.weights.height || (body.requireAll && body.weights.canopy > 0)) &&
            <p className="eco-caution">These settings exclude 2014. Enable vegetation height and allow missing tree cover in Edit model.</p>}
          {preview.blocked && <p className="eco-caution">{preview.blocked}</p>}
          <button type="button" className="eco-primary" onClick={start}
            disabled={busy || !token || !!preview.blocked || !status}>
            {historyInputsOnly ? "Check and download tree inputs" : regionalRainOnly ? "Refresh regional rainfall" :
              firesOnly ? "Confirm fire comparisons" : heightOnly ? "Confirm height download" : "Confirm and prepare"}</button>
        </>)}
    </div>
    <div>
      {firesOnly || regionalRainOnly || historyInputsOnly ? (preview && <strong>Regional storage · {size(preview.usedBytes)} of {size(preview.limitBytes)}</strong>)
        : <strong>Additional storage · {size(preview?.usedBytes ?? status?.usedBytes)} of {size(preview?.limitBytes ?? status?.limitBytes)}</strong>}
      {preview && <p>Planning allowances · Download {size(preview.downloadBytes)} · Working space {size(preview.workingBytes)} · Retained {size(preview.retainedBytes)}. Cached inputs can reduce these amounts.</p>}
      {historyInputsOnly ? <>
        {sameProduct && status?.historyIssues?.map(issue => <p key={issue} className="eco-caution">{issue}</p>)}
        <p>NASA tree cover requires Earthdata access for missing files. For new Copernicus downloads,
          choose the Copernicus option when reviewing the 30 m calculation.</p>
      </> : regionalRainOnly ? <p>Choose Load results when finished. Annual maps use complete years only.</p> : firesOnly ? <>
        {sameProduct && status?.fireIssues?.length > 0 && <details className="eco-caution">
          <summary>Missing comparisons and errors · {number(status.fireIssues.length)}</summary>
          {status.fireIssues.map(({name, detail}, index) => <p key={index}><b>{name}</b> · {detail}</p>)}
        </details>}
        <p>After loading results, open Browse fires and select a fire to see its available comparisons.</p>
      </> : heightOnly ? <p>{height2014?.detail}</p> : status?.sources?.filter(source => !historical || source.id === model.job).map((source, i) =>
        <p key={i}><b>{source.name}</b> · {source.state} {source.detail}</p>)}
      <small>Existing observations and results are reused where possible. Original NDVI updates remain in Map import.</small>
    </div>
  </section>;
}

export function AnalysisDock(props) {
  const { panel, showPanel, preparation } = props;
  const definition = calculationFor(props.editorId);
  const fires = panel === "fires";
  const Dock = fires ? "aside" : "section";
  const title = fires ? "Wildfire details" : "Analysis";
  // Other tools can temporarily replace the model. Only closing the dock or
  // loading a new archive ends the editing session.
  const drafts = React.useMemo(() => ({ [treeEvidence.id]: {}, [historicalTreeEvidence.id]: {} }),
    [!!panel, props.manifest]);
  const draft = drafts[definition?.id];
  const { status, loadMaps } = useContext(MapImports);
  const token = status?.token;
  const [height, setHeight] = useState(null);
  const [field, selectField] = useState(null);
  const grabber = useRef(null);
  useEffect(() => {
    const handle = grabber.current;
    if (!handle) return;
    const observer = new ResizeObserver(() => {
      handle.setAttribute("aria-valuenow", handle.parentElement.offsetHeight);
    });
    observer.observe(handle.parentElement);
    return () => observer.disconnect();
  }, [!!panel, fires]);
  const [version, setVersion] = useState(0);
  const last = useRef(preparation);
  const resize = next => setHeight(Math.max(160, Math.min(window.innerHeight * .61, next)));
  useEffect(() => {
    if (last.current !== preparation) setVersion(v => v + 1);
    last.current = preparation;
  }, [preparation]);
  if (!panel || (panel === "fog" && !props.fogProfile) || (panel === "atmosphere" && !props.atmosphereProfile)) return null;
  function available(id) {
    if (id === "atmosphere") return !!props.atmosphereProfile;
    if (id === "fog") return !!props.fogProfile;
    if (id === "fogLocal") return !!props.localFog;
    if (id === "lidar") return !!props.ecology && !!props.localTerrain;
    if (id === "fires") return props.fire.available;
    if (!props.ecology) return false;
    if (id === "regional") return props.manifest.regional;
    if (id === "mainland") return !!props.manifest.regional?.baseProducts;
    if (id === "model") return definition;
    if (id === "review") return definition?.review;
    return true;
  }
  function switchTool(id) {
    if (id === panel) return;
    if (id === "fires") props.fire.browse();
    else if (id === "prepare") {
      if (panel === "model" && definition) props.prepare(definition.job, draft.draft?.weights, draft.draft?.requireAll);
      else props.prepare();
    } else showPanel(id);
  }
  const family = families.find(tools=>tools.includes(panel)) || [];
  const tabs = [...family,...(panel==="model" ? ["prepare"] : fires && definition ? ["model"] : [])].filter(available);
  const destinations = ["fields","results"].filter(available);
  return <Dock className="eco-dock" aria-label={title} data-tool={panel}
    style={height ? { "--dock-height": height + "px" } : undefined}>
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
    <div className="eco-dock-tabs analysis-nav">
      {destinations.map(id=><button type="button" className="af-destination" key={id} aria-pressed={panel===id}
        onClick={()=>switchTool(id)}><Icon name={id==="fields"?"explore":"layers"}/>{panels[id]}</button>)}
      {tabs.map(id => <button key={id} type="button" className="af-tab"
        aria-pressed={id === panel} onClick={() => switchTool(id)}>{panels[id]}</button>)}
      {!!tabs.length && <select aria-label="Layer tool" value={panel} onChange={event => switchTool(event.target.value)}>
        {tabs.map(id => <option key={id} value={id}>{panels[id]}</option>)}
      </select>}
      {["lidar","fogLocal"].includes(panel) && <small>Saved automatically in {panel==="lidar"?"Local terrain":"Local fog"}</small>}
      <button type="button" aria-label={"Close " + title.toLowerCase()} onClick={() => showPanel("")}>×</button>
    </div>
    <div className="eco-content" key={panel === "indicators" ? "overview" : panel}>
      {fires ? props.children : panel === "fields" ? <AnalysisFields index={field ?? initialField(props.layer)}
          select={selectField} tools={props} switchTool={switchTool} available={available}/>
        : panel === "results" ? <ResultControls results={props.results} player={props.player} base={props.resultReference}
          chooseBase={props.chooseResultReference} underlays={props.backgrounds} split={props.split} still={props.still} openStudy={props.openStudy}/>
        : panel === "fog" && props.fogProfile ? <FogProfile {...props.fogProfile} token={token}/>
        : panel === "lidar" && props.localTerrain ? <LocalTerrain {...props.localTerrain} notes={props.notes} token={token}/>
        : panel === "fogLocal" && props.localFog ? <LocalFog {...props.localFog} token={token}/>
        : panel === "atmosphere" && props.atmosphereProfile ? <AtmosphereProfile options={{...props.atmosphereProfile, token}}/>
        : panel === "model" && definition ? <CalculatedLayerEditor key={definition.id} {...props} token={token} definition={definition} session={draft}
        sourceStatus={<TreeSourceStatus token={token} historical={definition === historicalTreeEvidence} />} /> : panel === "review" ? <Review {...props} token={token} />
        : panel === "mainland" ? <MainlandProducts key={version} {...props} token={token} loadMaps={loadMaps}/>
        : panel === "regional" ? <RegionalPreparation key={version} {...props} token={token} loadMaps={loadMaps} />
        : panel === "prepare" ? <Preparation key={version} {...props} token={token} loadMaps={loadMaps} />
        : <Inspector {...props} token={token} />}
    </div>
  </Dock>;
}
