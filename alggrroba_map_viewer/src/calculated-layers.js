import { defaults } from "./eco.js";
import { coveragePercent } from "./timeline.js";
import specifications from "./calculated-layer-specs.json" with { type: "json" };

export const inputColors = ["#6adfc0","#7bbbf5","#efd38b","#b5a2ff","#f49989"];

// A layer owns the source contract, eligibility rules, calibration and output
// style. The editor only deals with selections, named settings and preview cells.
export const treeEvidence = {
  id: "eco-score", ...specifications["eco-score"],
  endpoint: "tree-preview", storage: "algarroba.tree-models.v1",
  inputRule: "Select tree cover or vegetation height. At least one selected survey must cover this location and year.",
  caution: "Experimental evidence for trees, including orchards. Grass and shrubs can also look green. A score of 80 does not mean an 80% probability.",
  scope: scope => scope === "regional" ? "Approved mainland · available inputs" : "Original Andarax study",
  review: true,
  method: "Nine 10 m cells share one 30 m greenness measurement. Presets are exploratory settings. Comparing years with different survey coverage can mimic changes in vegetation.",
  published: manifest => ({ weights: manifest.eco?.weights ?? defaults, requireAll: !!manifest.eco?.requireAll }),
  supported: manifest => typeof manifest.eco?.treeRegional === "boolean",
  additionalYears: manifest => manifest.eco?.treeYears ?? [],
  presets: [
    { name: "Balanced", weights: defaults },
    { name: "Structure only", weights: { canopy: 45, height: 30, summer: 0, amplitude: 0, stability: 0 } },
    { name: "Seasonal emphasis", weights: { canopy: 25, height: 15, summer: 30, amplitude: 20, stability: 10 } },
    { name: "Post-fire structure", weights: { canopy: 50, height: 40, summer: 10, amplitude: 0, stability: 0 } },
  ],
};

export const historicalTreeEvidence = {
  id: "eco-history-score", ...specifications["eco-history-score"],
  endpoint: "history-preview", storage: "algarroba.history-models.v1",
  inputRule: "Select tree cover or height. A cell needs one of these selected inputs for the reference year.",
  caution: "The historical score ranks evidence for trees on a 30 m grid. It cannot establish the probability of a tree or measure recovery on its own.",
  method: "Satellite models can share Landsat inputs with NDVI. Different sources or survey periods can mimic change. A reference period spanning a fire can mix pre-fire and post-fire conditions. Where tree cover and height are both missing, modelled median vegetation height can include shrubs. Requiring all five inputs excludes those cells.",
  scope: () => "Approved mainland · 30 m",
  published: manifest => readModel(historicalTreeEvidence, manifest.eco?.history),
  supported: manifest => !!manifest.eco?.history,
  years: manifest => manifest.eco?.history?.years || [],
  presets: treeEvidence.presets,
};

const definitions = [treeEvidence, historicalTreeEvidence];
export function calculationFor(id) {
  return definitions.find(layer => layer.id === id || layer.related?.includes(id));
}

// Coverage belongs to one published frame. A missing cursor reading says
// nothing about the rest of the map, and a draft can use different weights.
export function treeCoverage(manifest, id, year) {
  const definition = calculationFor(id);
  if (!definition || !year) return null;
  const frame = (key, y) => manifest.layers.find(l => l.id === key)?.frames?.find(
    f => Number(f.year || f.captured?.slice(0,4)) === y);
  const historical = definition === historicalTreeEvidence;
  const map = frame(definition.id, year);
  const height = frame("eco-height", year);
  const earlyHeight = !historical && year === 2014 && !frame("eco-canopy", year);
  const pilot = earlyHeight && !map?.regionalTree && height && !height.regionalTree;
  const links = [];
  function offer(model, y, resolution) {
    const target = frame(model.id, y);
    if (target?.regionalTree && target.coverage > 0) {
      links.push({ id: model.id, date: target.captured, label: y + " · " + resolution + " m",
        coverage: coveragePercent(target.coverage) });
    }
  }
  if (earlyHeight || (historical && year !== 2020)) offer(treeEvidence, 2020, 10);
  if (historical) offer(treeEvidence, year, 10);
  else offer(historicalTreeEvidence, year, 30);
  if (pilot) return {
    label: "2014 · 10 m pilot areas",
    detail: "No 10 m canopy estimate for 2014. Laser height around pilot fires and selected sites covers " +
      (Number.isFinite(height.coverage) ? coveragePercent(height.coverage) + " of the original Andarax study" : "selected sites") +
      ". Reweighting cannot extend that footprint.",
    links, pilot: true, earlyHeight,
  };
  if (earlyHeight && (map?.regionalTree || height?.regionalTree)) {
    const heightCoverage = map?.treeCoverage?.height ?? height?.coverage;
    return {
      label: Number.isFinite(map?.coverage) ? "2014 · " + coveragePercent(map.coverage) + " of mainland scored" :
        "2014 · No 10 m score saved",
      detail: "2014–15 laser height" + (Number.isFinite(heightCoverage) ? " · " + coveragePercent(heightCoverage) + " of mainland" : "") +
        ". No 10 m canopy estimate for 2014. Ambiguous zero heights stay blank.",
      links, earlyHeight,
    };
  }
  if (!map && !historical && treeEvidence.additionalYears(manifest).includes(year)) return {
    label: year + " · No saved 10 m score",
    detail: "Survey inputs are available for preview. Recalculate with compatible settings and load results to add this year to the timeline.",
    links, previewOnly: true,
  };
  if (!map?.regionalTree || !Number.isFinite(map.coverage)) return null;
  return {
    label: year + " · " + coveragePercent(map.coverage) + " of mainland scored",
    detail: ["canopy","height"].map((key,i) => (i ? "Height " : "Tree cover ") +
      (Number.isFinite(map.treeCoverage?.[key]) ? coveragePercent(map.treeCoverage[key]) : "unavailable"))
      .concat(map.canopySource || []).join(" · "),
    links,
  };
}

export function previewYears(layer, manifest) {
  // An independent archive can contain earlier sources than the display layers,
  // and a strict published model can omit years that a different draft can use.
  if (layer.years) return [...new Set(layer.years(manifest).map(Number).filter(Number.isInteger))].sort((a,b) => a-b);
  const anchors = layer.inputs.filter(item => item.anchor);
  const ids = new Set([layer.id, ...(anchors.length ? anchors : layer.inputs).map(item => item.layer)]);
  const dates = manifest.layers.filter(item => ids.has(item.id)).flatMap(item =>
    (item.frames || []).map(frame => Number(frame.year || frame.captured?.slice(0, 4))));
  // Newly saved surveys can be previewed before the first score is published.
  // Greenness-only years and the separate historical archive are not anchors.
  dates.push(...(layer.additionalYears?.(manifest) ?? []));
  return [...new Set(dates.filter(Number.isInteger))].sort((a, b) => a - b);
}

export function readModel(layer, config) {
  const weights = {};
  for (const { key } of layer.inputs) {
    const value = config?.weights?.[key];
    weights[key] = Number.isFinite(value) && value >= 0 && value <= 100 ? value : layer.defaults[key];
  }
  return { weights, requireAll: config?.requireAll === true };
}

export function validModel(layer, config) {
  const anchors = layer.inputs.filter(input => input.anchor);
  return (anchors.length ? anchors : layer.inputs).some(({key}) => config.weights[key] > 0);
}

// Interpolation also handles descending scales. Missing samples stay distinct
// from real zeroes at every stage, including the displayed weight fractions.
export function scaled({scale: [low, high]}, value) {
  return Number.isFinite(value) ? Math.min(1, Math.max(0, (value-low)/(high-low))) : null;
}

export function evaluate(layer, config, inputs, index = 0, detail = true) {
  if (layer.evaluate) return layer.evaluate(config, inputs, index, detail);
  const rows = detail ? [] : null;
  let total = 0, available = 0, sum = 0, squared = 0;
  let anchor = false, required = false;
  for (const input of layer.inputs) {
    const {key} = input;
    const value = inputs[key]?.[index];
    const z = scaled(input, value);
    const weight = config.weights[key];
    total += weight;
    if (input.anchor) required = true;
    if (weight && z !== null) {
      if (input.anchor) anchor = true;
      available += weight;
      sum += z * weight;
      squared += z * z * weight;
    }
    if (detail) rows.push({input, weight, value, z});
  }
  const eligible = available > 0 && (!required || anchor) && (!config.requireAll || available === total);
  if (detail) for (const row of rows) {
    row.selected = total ? 100 * row.weight / total : 0;
    row.effective = eligible && row.z !== null ? 100 * row.weight / available : 0;
    row.points = eligible && row.z !== null && row.weight ? row.effective * row.z : null;
  }
  if (!eligible) return {rows, score: null, quality: null, missingAnchor: required && !anchor};
  const mean = sum / available;
  const spread = Math.sqrt(Math.max(0, squared / available - mean * mean));
  return {rows, score: 100 * mean, quality: 100 * available / total * Math.max(0, 1-spread)};
}

export function previewRaster(layer, config, grid, quality = false) {
  if (!grid) return null;
  const values = new Float32Array(grid.width * grid.height);
  for (let i = 0; i < values.length; i++) {
    const result = evaluate(layer, config, grid.inputs, i, false);
    values[i] = (quality ? result.quality : result.score) ?? NaN;
  }
  return values;
}

export function paletteTable(colors) {
  const stops = colors.map(([,color]) => [1,3,5].map(i => parseInt(color.slice(i,i+2),16)));
  return Array.from({length: 101}, (_, n) => {
    const i = Math.max(0, colors.findIndex(([stop]) => n <= stop) - 1);
    const fraction = (n - colors[i][0]) / (colors[i+1][0] - colors[i][0]);
    return stops[i].map((v, k) => Math.round(v + (stops[i+1][k] - v) * fraction));
  });
}
