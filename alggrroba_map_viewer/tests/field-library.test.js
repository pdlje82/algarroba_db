import test from "node:test";
import assert from "node:assert/strict";
import { fieldCatalogue, matchesLayer, migrateLibrary } from "../src/field-library.js";
import { cycles } from "../src/rain-choices.js";

const items = ids => ids.map(id => Object.freeze({ id }));
const groupIds = fields => Object.fromEntries(fields.flatMap(field => field.groups.map(group =>
  [group.title, group.items.map(item => item.id)])));

test("the library keeps one home and the original object for each archive layer", () => {
  const built = Object.freeze({ id: "ndmi", frames: [{ asset: "frame" }] });
  const input = Object.freeze([...items(["ndmi", "ndvi", "ndvi-3day-hls", "ndvi-monthly-fused",
    "rgb", "al20-ams-series-b", "al20-pnoa-current", "land-cover", "eco-orchards", "aspect",
    "osm", "mtn25", "ign-imagery", "eco-hatch", "watercourses",
    "gador-projects", "gador-plantations", "gador-restoration", "wildfires",
    "eco-discrepancy", "eco-controls", "eco-recovery"]), built]);
  const fields = fieldCatalogue(input);
  assert.deepEqual(fields.map(f => [f.id, f.number]), [
    ["refs", ""], ["land", "01"], ["water", "02"], ["veg", "03"], ["restoration","04"], ["risk", "05"],
  ]);
  assert.deepEqual(groupIds(fields), {
    "Reference maps": ["mtn25", "ign-imagery", "osm"],
    Terrain: ["aspect"],
    "Soils & land use": ["land-cover", "eco-orchards"],
    Imagery: ["al20-pnoa-current", "al20-ams-series-b", "rgb"],
    "Moisture & drainage": ["ndmi", "watercourses"],
    Greenness: ["ndvi-monthly-fused", "ndvi-3day-hls", "ndvi"],
    "Planting history": ["gador-plantations", "gador-projects"],
    "Post-fire work": ["gador-restoration"],
    Wildfires: ["wildfires"],
    "Fire recovery": ["eco-recovery", "eco-controls", "eco-discrepancy"],
  });
  assert.equal(fields.find(f => f.id === "water").groups[0].items[0], built);
  assert.ok(fieldCatalogue([]).every(field => !field.groups.length));
});

test("every seasonal and custom total remains selectable separately from greenness and trends", () => {
  const totals = ["eco-rain-daily", "eco-rain", ...Object.keys(cycles).map(key => "eco-rain-" + key), "eco-rain-custom"];
  const changes = ["anomaly", "trend", "relative", "difference", "share", "confidence"].map(key => "eco-rain-" + key);
  const dynamics = ["annual", "amplitude", "summer", "winter", "contrast", "median", "stability",
    "trend", "sensitivity", "quality"].map(key => "eco-" + key);
  const weather = ["pti", "era5-land"].flatMap(id => ["rain", "tmin", "tmax"].map(key => id + "-" + key));
  const fields = fieldCatalogue(items([...totals, ...changes, ...dynamics, ...weather].reverse()));
  assert.deepEqual(groupIds(fields), {
    Rainfall: totals, "Rainfall change": changes, "Weather archives": weather, "Vegetation dynamics": dynamics,
  });
});

test("regional surveys keep their IDs and active fire priority without hiding other studies", () => {
  const surveys = ["a", "b"].flatMap(fire => ["canopy", "height", "score", "support"].map(type => ({
    id: "regional-tree-" + fire.repeat(16) + "-" + type, product: "structure", regional: true, fire,
  })));
  const groups = groupIds(fieldCatalogue([...surveys, ...items(["eco-score", "eco-history-score", "extra"]),
    { id: "custom-basemap", group: "Reference maps" }, { id: "station", kind: "station" }], "b"));
  assert.deepEqual(groups["Canopy & height"], [4, 5, 0, 1].map(i => surveys[i].id));
  assert.deepEqual(groups["Tree evidence"], ["eco-score", "eco-history-score", ...[6, 7, 2, 3].map(i => surveys[i].id)]);
  assert.deepEqual(groups["Reference maps"], ["custom-basemap"]);
  assert.deepEqual(groups["Weather archives"], ["station"]);
  assert.deepEqual(groups["Other maps"], ["extra"]);
});

test("migration respects exclusions and keeps positive choices across tasks and archives", () => {
  const old = Object.freeze({
    explore: Object.freeze({ ndmi: false, ndvi: true, "eco-score": false }),
    fires: Object.freeze({ absent: true, ndvi: false }),
    trees: Object.freeze({ "eco-score": true, absent: false, malformed: "true" }),
  });
  const layers = items(["ndmi", "ndvi", "eco-score", "ndvi-monthly-fused"]);
  const { defaults, included } = migrateLibrary(old, layers);
  assert.deepEqual(defaults, new Set(["ndmi", "eco-score", "ndvi-monthly-fused"]));
  assert.deepEqual(included, new Set(["ndvi", "absent", "eco-score", "ndvi-monthly-fused"]));
  assert.deepEqual(migrateLibrary(null, layers).included, defaults);
});

test("search includes providers, aliases, geography and scale without scanning frames", () => {
  const moisture = { id: "ndmi", resolution: 20, scope: { name: "Almería · Níjar" },
    get frames() { throw new Error("search should not touch imagery"); } };
  assert.ok(matchesLayer(moisture, "  EARTH search 20m niJar NDMI ", "Water", "Moisture & drainage"));
  assert.ok(matchesLayer(moisture, "vegetation moisture"));
  assert.ok(matchesLayer(moisture, "drainage water", "Water", "Moisture & drainage"));
  assert.ok(matchesLayer({ id: "gador-projects" }, "sierra de gador"));
  assert.ok(matchesLayer({ id: "mtn25" }, "topographic map offline"));
  assert.ok(matchesLayer({ id: "custom", metadata: { provider: "Rágol" }, aliases: ["foo"] }, "ragol foo"));
  assert.ok(matchesLayer({ id: "wildfires", sources: [{ name: "Incendios" }] }, "incendios"));
  assert.ok(matchesLayer(moisture, "  "));
  assert.equal(matchesLayer(moisture, "NDVI"), false);
});
