import React, { useEffect, useMemo, useRef, useState } from "react";
import { api, number, readPreferences, storePreferences } from "./eco.js";
import { evaluate, inputColors as accents, paletteTable, previewRaster, previewYears, readModel, scaled, treeCoverage, validModel } from "./calculated-layers.js";
import { TreeCoverage } from "./tree-coverage.jsx";
import { ReadingGuide } from "./reading-guide.jsx";
import { LocationLink } from "./analysis-location.jsx";
import { noteLocation } from "./location-labels.js";
import { terms } from "./terms.jsx";
import "./calculated-layer-editor.css";

const emptyInputs = {};
const fmt = (n, digits = 1) => Number.isFinite(n) ? n.toFixed(digits) : "—";

function useSamples(layer, token, year, coordinates, kind, attempt) {
  const request = coordinates && token && year ? JSON.stringify({year, [kind]: coordinates}) : "";
  const [result, setResult] = useState(null);
  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const grid = await api(layer.endpoint, JSON.parse(request), token, controller.signal);
        if (!controller.signal.aborted) setResult({request, grid});
      } catch (e) {
        if (!controller.signal.aborted) setResult({request, error: e.message});
      }
    }, kind === "point" ? 130 : 240);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [layer, token, request, kind, attempt]);
  return result?.request === request ? result : {loading: !!request};
}

function usePreviewLocation(player, probe) {
  const [bounds, setBounds] = useState(null);
  const [cursor, setCursor] = useState(null);
  useEffect(() => {
    if (!player) return;
    const map = player.map;
    const move = () => {
      const area = map.getBounds().toArray().flat();
      if (area.every(Number.isFinite)) setBounds(area);
      setCursor(map.getCenter().toArray());
    };
    move();
    map.on("moveend", move);
    map.on("resize", move);
    return () => { map.off("moveend", move); map.off("resize", move); };
  }, [player]);
  useEffect(() => {
    if (!player || probe) return;
    const map = player.map;
    const follow = event => {
      if (!map.isMoving()) setCursor(event.lngLat.toArray());
    };
    map.on("mousemove", follow);
    return () => map.off("mousemove", follow);
  }, [player, probe]);
  return {bounds, point: probe?.geometry.coordinates ?? cursor};
}

function thumbnail(grid, input) {
  const raw = grid?.inputs[input.key];
  if (!raw) return null;
  return Float32Array.from(raw, value => {
    const z = scaled(input, value);
    return z === null ? NaN : z * 100;
  });
}

// Preview maps share the source grid. Transparent cells are genuinely missing.
function Raster({ grid, values, palette, point, label }) {
  const ref = useRef(null);
  const table = useMemo(() => paletteTable(palette), [palette]);
  useEffect(() => {
    if (!values || !grid) return;
    const context = ref.current.getContext("2d");
    const image = context.createImageData(grid.width, grid.height);
    for (let i = 0; i < values.length; i++) {
      const value = values[i];
      if (!Number.isFinite(value)) continue;
      const color = table[Math.min(100, Math.max(0, Math.round(value)))];
      image.data.set(color, i*4);
      image.data[i*4+3] = 255;
    }
    context.putImageData(image, 0, 0);
  }, [values, table, grid]);
  if (!grid || !values) return <span className="calc-blank" aria-label="No preview">—</span>;
  const [w,s,e,n] = grid.bounds;
  const x = point && (point[0]-w)/(e-w);
  const y = point && (n-point[1])/(n-s);
  return <span className="calc-raster" style={{"--ratio": grid.width / grid.height, aspectRatio: grid.width + "/" + grid.height}}>
    <canvas ref={ref} width={grid.width} height={grid.height} role="img" aria-label={label} />
    {point && x>=0 && x<=1 && y>=0 && y<=1 && <i style={{left:x*100+"%", top:y*100+"%"}} />}
  </span>;
}

function OutputMap({ layer, grid, point, config, title, quality }) {
  const values = useMemo(() => previewRaster(layer, config, grid, quality), [layer,config,grid,quality]);
  const hasData = useMemo(() => values?.some(Number.isFinite), [values]);
  return <div className="calc-map">
    <strong>{title}</strong>
    <div>{values && !hasData ? <span>No supported cells</span> :
      <Raster grid={grid} point={point} values={values} palette={quality ? layer.qualityPalette : layer.palette} label={title+" preview"}/>}</div>
  </div>;
}

function InputRow({row, layer, grid, pending, edit, restore, color}) {
  const {input, weight, selected, z, value, points, effective} = row;
  const {title, unit, key, digits, scale} = input;
  const values = useMemo(() => thumbnail(grid,input), [grid,input]);
  const state = !weight ? "Off" : pending ? "Reading" : z === null ? "Missing" : "Available";
  const tip = input.help + " Scale from " + scale[0] + " to " + scale[1] + " " + unit +
    " gives 0 to 100 points. Values beyond these limits are clipped.";
  return <div className="calc-row" data-state={state} style={{"--indicator": color}}>
    <label title={tip}>
      <input type="checkbox" checked={weight>0} aria-label={title} onChange={event => edit(key,event.target.checked ? restore : 0)} />
      <span className="calc-thumb"><Raster grid={grid} values={values} palette={layer.palette} label={title+" scaled evidence"} /></span>
      <span>{title}<small><i />{state === "Missing" ? "Missing here" : state} · {scale[0]} → {scale[1]} {unit}</small></span>
    </label>
    <label className="calc-slider" title="The percentage is your share of the selected weights. The slider sets the relative weight from 0 to 100.">
      <input type="range" min="0" max="100" step="1" value={weight} aria-label={title+" weight"}
        aria-valuetext={weight + " relative weight, " + number(selected,1) + "% selected"} onChange={e => edit(key,Number(e.target.value))}/>
      <output>{number(selected,1)}%</output>
    </label>
    <div className="calc-readings">
      <span title="Original observation at this location"><small>Value</small> {fmt(value,digits)}{Number.isFinite(value) && unit !== "NDVI" ? unit : ""}</span>
      <span title={tip}><small>Scaled</small> {z === null ? "—" : fmt(100*z)}</span>
      <span title="Weight after excluding missing inputs"><small>Used</small> {effective ? number(effective,1)+"%" : "—"}</span>
      <b title="Scaled value multiplied by the weight used here"><small>Points</small> {fmt(points)}</b>
    </div>
  </div>;
}

function useConfigurations(layer, published, session) {
  const [saved, setSaved] = useState(() => {
    const stored = readPreferences(layer.storage);
    const experiments = Array.isArray(stored.experiments) ?
      stored.experiments.filter(item => typeof item?.name === "string" && item.name)
        .map(item => ({name:item.name,...readModel(layer,item)})) : [];
    return {experiments, current: experiments.some(c => c.name === stored.current) ? stored.current : ""};
  });
  const { experiments, current } = saved;
  const chosen = experiments.find(c => c.name === current);
  const [choice, setChoice] = useState(session.choice ?? (chosen ? "saved:"+current : ""));
  const [name, setName] = useState(session.name ?? current);
  const [draft, setDraft] = useState(() => readModel(layer,session.draft ?? chosen ?? published));
  const [notice, setNotice] = useState("");
  const previous = useRef(session.previous ?? {...layer.defaults});
  useEffect(() => {
    Object.assign(session, {draft, choice, name, previous:previous.current});
  }, [session, draft, choice, name]);
  const exists = experiments.some(item => item.name === name.trim());
  const configs = useMemo(() => [
    {id:"", name:"Current map settings", config:published},
    ...layer.presets.map((c,i) => ({id:"preset:"+i,name:c.name,config:c})),
    ...experiments.map(c => ({id:"saved:"+c.name,name:c.name,config:c}))
  ], [layer,published,experiments]);

  function remember(key, list, status = "") {
    const next = {current:key, experiments:list};
    setSaved(next);
    setNotice(storePreferences(next,layer.storage) ? status : "Browser storage unavailable. Changes are temporary.");
  }
  function select(id, list = experiments, status = "") {
    const config = readModel(layer,configs.find(c => c.id === id)?.config ?? published);
    const key = id.startsWith("saved:") ? id.slice(6) : "";
    previous.current = {...layer.defaults};
    setDraft(config);
    setChoice(id);
    setName(key);
    remember(key,list,status);
  }
  function save() {
    const key = name.trim();
    if (!key || !validModel(layer,draft)) return;
    const list = [...experiments.filter(item => item.name !== key),{name:key,...draft}];
    setName(key);
    setChoice("saved:"+key);
    remember(key,list,"Saved in this browser.");
  }
  function edit(key,weight) {
    if (!weight && draft.weights[key]) previous.current[key] = draft.weights[key];
    setDraft({...draft,weights:{...draft.weights,[key]:weight}});
    setNotice("");
  }
  return {draft,edit,previous,choice,configs,select,name,setName,save,exists,notice,
    setStrict: requireAll => {setDraft({...draft,requireAll}); setNotice("");},
    remove: () => select("",experiments.filter(item => item.name !== current),"Configuration removed.")};
}

function Options({items}) {
  return items.map(({id,name}) => <option key={id} value={id}>{name}</option>);
}

export function CalculatedLayerEditor({definition:layer, session, manifest, notes, player, analysisNote, currentDate,
    layerId, chooseLayer, token, prepare, sourceStatus}) {
  const published = useMemo(() => layer.published(manifest),[layer,manifest]);
  const model = useConfigurations(layer,published,session);
  const {draft,edit,choice,configs} = model;
  const valid = validModel(layer,draft);
  const years = useMemo(() => previewYears(layer,manifest),[layer,manifest]);
  const currentYear = Number(currentDate?.slice(0,4));
  const onModel = layerId === layer.id || layer.related?.includes(layerId);
  const [year,setYear] = useState(() => onModel && years.includes(currentYear) ? currentYear :
    session.year ?? (years.includes(currentYear) ? currentYear : years.at(-1)));
  const coverage = treeCoverage(manifest, layer.id, year);
  const [fixedProbe,setFixedProbe] = useState(session.fixedProbe);
  const place = fixedProbe ?? (analysisNote?.geometry.type==="Point" ? analysisNote.id : "");
  const [compare,setCompare] = useState(session.compare ?? null);
  const [quality,setQuality] = useState(session.quality ?? false);
  useEffect(() => {
    Object.assign(session, {year,fixedProbe,compare,quality});
  },[session,year,fixedProbe,compare,quality]);
  const [attempt,retry] = useState(0);
  const probes = notes.filter(item => item.geometry.type === "Point");
  const probe = probes.find(item => String(item.id) === place);
  const {bounds,point} = usePreviewLocation(player,probe);
  const compatible = layer.supported?.(manifest) ?? true;
  const source = useSamples(layer,compatible && token,year,bounds,"bounds",attempt);
  const location = useSamples(layer,compatible && token,year,point,"point",attempt);
  const preview = source.grid;
  const inputs = location.grid?.inputs ?? emptyInputs;
  const result = evaluate(layer,draft,inputs);
  const reference = useMemo(() => {
    const option = configs.find(c => c.id === compare);
    return option && {...option,config:readModel(layer,option.config)};
  },[configs,compare,layer]);
  const other = reference && evaluate(layer,reference.config,inputs);
  const lastYear = useRef(currentYear);
  useEffect(() => {
    if (onModel && lastYear.current !== currentYear && years.includes(currentYear)) {
      setYear(currentYear);
      lastYear.current = currentYear;
    }
  },[currentYear,years,onModel]);
  function previewYear(next) {
    setYear(next);
    if (onModel && manifest.layers.find(l => l.id === layerId)?.frames.some(f => f.captured?.startsWith(String(next)))) {
      chooseLayer(layerId,next+"-12-31");
    }
  }
  const enabled = result.rows.filter(row => row.weight);
  const available = enabled.filter(row => row.z !== null);
  const error = location.error || source.error;
  const ready = !!location.grid;
  const coordinates = point && point.map(v => v.toFixed(5)).join(", ");
  const warning = !year ? "No local survey years are available. Load the survey data and reload the archive." :
    !valid ? layer.inputRule : !ready ? "" :
    result.missingAnchor ? layer.inputRule :
    result.score === null ? "A selected input is missing here. Strict mode leaves this cell blank." :
    enabled.length !== available.length ? "Missing inputs have been excluded. The remaining weights are rescaled here." : "";
  return <section className="calc-editor" aria-label="Layer editor">
    <header className="calc-head">
      <strong>{layer.title}</strong>
      <div className="calc-control-pair">
        <select aria-label="Model configuration" value={choice} onChange={e => model.select(e.target.value)}>
          <Options items={configs}/>
        </select>
        <button type="button" onClick={() => model.select("preset:0")}>Reset</button>
      </div>
      <span className="calc-spacer" />
      <label>Preview year
        <select aria-label="Preview year" value={year || ""} onChange={e => previewYear(Number(e.target.value))}>
          {years.map(y => <option key={y}>{y}</option>)}
        </select>
      </label>
      <div className="calc-control-pair">
        <select value={probe ? place : ""} aria-label="Preview location" title={coordinates}
          onChange={e => setFixedProbe(e.target.value)}>
          <option value="">Map cursor</option>
          {probes.map(note => <option key={note.id} value={note.id}>{noteLocation(note).label}</option>)}
        </select>
        <LocationLink label="preview probe" linked={fixedProbe===undefined} change={next=>setFixedProbe(next ? undefined : place)}
          reason={analysisNote?.geometry.type==="Polygon" ? "The tree preview uses a probe or the map cursor." : undefined}/>
        <button type="button" aria-label="Refresh preview inputs" title="Read the latest downloaded inputs" onClick={() => retry(n=>n+1)}>↻</button>
      </div>
      <button type="button" className="eco-primary" disabled={!valid || !compatible || !token || !year}
        onClick={() => prepare(layer.job,draft.weights,draft.requireAll)}>Recalculate map</button>
    </header>
    {coverage && <div className="calc-coverage"><span>{coverage.previewOnly ? "Preview" : "Saved map"}</span>
      <TreeCoverage info={coverage} chooseLayer={chooseLayer}/>
      {coverage.earlyHeight && (!draft.weights.height || (draft.requireAll && draft.weights.canopy > 0)) ?
        <small className="eco-caution">To score 2014, enable height and allow missing canopy.</small> :
        coverage.pilot && <small>{preview?.scope === "regional"
          ? "Preview uses mainland heights. Recalculate and load results to update the map."
          : "Check the optional 2014–15 mainland survey in Preparation."}</small>}
    </div>}
    {!compatible ? <p className="eco-caution" role="alert">This window is running an older server. Launch the viewer again to use the regional editor. Downloads can continue.</p> :
      error ? <p className="eco-caution" role="alert">{error} <button type="button" onClick={() => retry(n=>n+1)}>Retry</button></p> : null}
    <article className="calc-inputs">
      <div className="calc-row calc-labels">
        <strong>Input layers</strong><span>Weight</span><span>Value</span><span title="Scaled to 0–100">Scaled</span>
        <span title="Effective weight at this location">Used</span><span>Points</span>
      </div>
      {result.rows.map((row,i) => <InputRow key={row.input.key} row={row} layer={layer} grid={preview} pending={!ready}
        edit={edit} restore={model.previous.current[row.input.key] || layer.defaults[row.input.key] || 1} color={accents[i%accents.length]}/>)}
      <div className="calc-controls">
        <label title="Keep the input mix consistent across years. A missing selected input leaves a blank cell.">
          <input type="checkbox" checked={draft.requireAll} aria-label="Require all selected inputs"
            onChange={e=>model.setStrict(e.target.checked)}/>Require all selected inputs</label>
        <span>{draft.requireAll ? "Same inputs every year · gaps stay blank" : "Rescale where selected tree cover or height is available"}</span>
      </div>
      <details className="calc-help">
        <summary>How the calculation works</summary>
        <p>{layer.inputRule} Each scale runs from 0 to 100. Values outside its range are clipped. The points in each row are the scaled value multiplied by the share used at this location. Add the points to get the score.</p>
        <p>Quality measures coverage and agreement. It multiplies the available fraction of selected weight by one minus the weighted standard deviation of inputs scaled to 0–1, then by 100. Disabling an input can raise quality without improving accuracy.</p>
        <p>{layer.caution} {layer.method}</p>
        {layer.inputs.map(input => <p key={input.key}><b>{input.title}</b> · {input.help}</p>)}
      </details>
      <form className="calc-save" onSubmit={e=>{e.preventDefault();model.save();}}>
        <input aria-label="Experiment name" type="text" maxLength="70" value={model.name} placeholder="Name this configuration"
          onChange={e => model.setName(e.target.value)} />
        <button type="submit" disabled={!model.name.trim() || !valid}>{model.exists ? "Update" : "Save"}</button>
        {choice.startsWith("saved:") && <button type="button" disabled={model.name !== choice.slice(6)} onClick={model.remove}>Delete</button>}
        <small role="status">{model.notice || "Saved in this browser only"}</small>
      </form>
    </article>
    <aside className="calc-result">
      <div className="calc-title"><strong>Live preview</strong><small>{ready ? available.length+" of "+enabled.length+" inputs here" : year ? "Reading inputs…" : "No local inputs"}</small></div>
      <div className="calc-numbers">
        <div><span>Score</span> <b data-testid="model-score">{fmt(result.score)}</b><span> / 100</span></div>
        <div><span>Quality</span> <b>{fmt(result.quality)}</b><span> / 100</span></div>
      </div>
      <div className="calc-bar" aria-label="Points contributed to the score">
        {result.rows.map(({input,points},i) => points>0 && <span key={input.key} title={input.title+" · "+fmt(points)+" pts"}
          style={{width:points+"%",background:accents[i%accents.length]}}/>)}
      </div>
      {warning && <small className="eco-caution">{warning}</small>}
      {location.grid?.proxyHeight && <small className="eco-caution">
        {terms("GPW")} median height only at this location. The estimate can include shrubs and gives weaker evidence for trees.
      </small>}
      <div className="calc-options">
        <select aria-label="Preview output" value={quality ? "quality" : "score"} onChange={e=>setQuality(e.target.value==="quality")}>
          <option value="score">Score</option><option value="quality">Quality</option>
        </select>
        <select aria-label="Compare configuration" value={reference ? compare : "none"} onChange={e=>setCompare(e.target.value==="none" ? null : e.target.value)}>
          <option value="none">Compare with…</option>
          <Options items={configs}/>
        </select>
      </div>
      <div className="calc-maps">
        <OutputMap title={source.loading ? "Sampling visible area…" : "Draft"} layer={layer} grid={preview} point={point} config={draft} quality={quality}/>
        {reference && <OutputMap title={reference.name+" · "+fmt(quality ? other.quality : other.score)}
          layer={layer} grid={preview} point={point} config={reference.config} quality={quality}/>}
      </div>
      <div className="calc-ramp">0 <span style={{background:"linear-gradient(90deg,"+(quality ? layer.qualityPalette : layer.palette)
        .map(([stop,color])=>color+" "+stop+"%").join(",")+")"}}/> 100</div>
      {preview?.historySources && <small><b>{year} preview sources</b> · {location.grid?.historySources?.length
        ? <>At this point · {terms(location.grid.historySources.join(" · "))}</>
        : <>In view · {terms(preview.historySources.join(" · ") || "No sampled inputs")}</>}</small>}
      <small>{preview ? layer.scope(preview.scope)+" · North up · " : ""}Sampled preview. The main map keeps its published values until you load the rebuilt maps.</small>
      <ReadingGuide title={quality ? "preview quality" : "the draft score"} sections={[
        ["Reading the preview",quality ? "Higher values mean more of the selected weight is available and the inputs agree more closely. Removing a conflicting input can raise quality without making the result more accurate." :
          "Each coloured segment adds points from one input. An input scaled to 80 out of 100 with a used weight of 25% contributes 20 points. The total ranks evidence for trees. Canopy cover is a separate measurement."],
        ["Compare settings","Use Compare with to hold the location and year fixed. A change between previews comes from the model settings. A blank sample lacks the evidence required by that configuration."],
      ]}/>
    </aside>
    {sourceStatus}
  </section>;
}
