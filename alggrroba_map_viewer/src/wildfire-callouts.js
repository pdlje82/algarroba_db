import maplibregl from "maplibre-gl";
import { leaderStart, placeCallouts, studyCoverage, terrainTarget } from "./wildfire-layout.js";

const controls = ".map-label, .map-status, .terrain-navigation, .terrain-credit, .maplibregl-ctrl, .map-note-marker";
const svg = name => document.createElementNS("http://www.w3.org/2000/svg", name);

function arrow(point, box) {
  const start = leaderStart(box, point);
  const length = Math.hypot(start.x - point.x, start.y - point.y);
  const dx = (start.x - point.x) / length, dy = (start.y - point.y) / length;
  const at = (along, across) =>
    (point.x + dx * along - dy * across) + " " + (point.y + dy * along + dx * across);
  const head = Math.min(11, length * 0.6);
  return "M" + at(0, 0) + "L" + at(head, 4.5) + "L" + at(head - 2, 1) +
    "L" + at(length, 1.3) + "L" + at(length, -1.3) + "L" + at(head - 2, -1) +
    "L" + at(head, -4.5) + "Z";
}

function makeCard({ feature, summary }, open) {
  const card = document.createElement("div");
  card.className = "wildfire-notice";
  card.setAttribute("role", "status");
  const button = document.createElement("button");
  button.type = "button";
  button.setAttribute("aria-label", "Open wildfire " + feature.properties.name);
  button.setAttribute("aria-description", summary);
  button.title = feature.properties.name + " · " + summary;
  button.addEventListener("click", event => {
    event.stopPropagation();
    open(feature);
  });
  const flame = document.createElement("span");
  flame.setAttribute("aria-hidden", "true");
  flame.textContent = "🔥";
  const label = document.createElement("span");
  const name = document.createElement("strong");
  name.textContent = feature.properties.name;
  const detail = document.createElement("small");
  const date = summary.split(" · ")[0];
  const area = document.createElement("span");
  area.textContent = summary.slice(date.length);
  detail.append(date, area);
  label.append(name, detail);
  button.append(flame, label);
  card.append(button);
  const line = svg("path");
  line.classList.add("wildfire-leader");
  for (const event of ["pointerenter", "pointerleave", "focus", "blur"]) {
    button.addEventListener(event, () => line.classList.toggle("highlight", button.matches(":hover, :focus-visible")));
  }
  return { feature, summary, card, line };
}

// One layout per map pane. Marker timers, the fire catalogue and the animation
// clock remain independent of placement. Work only when the view or labels change.
export class WildfireCallouts {
  constructor(map, boundary, open) {
    this.map = map;
    this.open = open;
    this.rings = boundary.type === "Polygon" ? boundary.coordinates : boundary.coordinates.flat();
    this.cards = new Map();
    this.pane = map.getContainer();
    this.panel = this.pane.parentElement;
    this.root = document.createElement("div");
    this.root.className = "wildfire-callouts";
    this.lines = svg("svg");
    this.lines.setAttribute("aria-hidden", "true");
    this.root.append(this.lines);
    this.pane.append(this.root);

    this.schedule = () => {
      if (!this.cards.size || this.pending) return;
      this.pending = requestAnimationFrame(() => {
        this.pending = null;
        this.layout();
      });
    };
    this.move = () => {
      this.coverage = null;
      this.schedule();
    };
    this.terrain = event => {
      if (event.sourceId === "terrain-dem") this.move();
    };
    map.on("move", this.move);
    map.on("resize", this.move);
    map.on("terrain", this.move);
    map.on("sourcedata", this.terrain);
    this.resize = new ResizeObserver(this.schedule);
    this.change = new MutationObserver(this.schedule);
    this.change.observe(this.panel, { childList: true });
    this.change.observe(map.getCanvasContainer(), { childList: true });
    this.change.observe(this.panel.parentElement, { childList: true });
    const datePanel = this.panel.querySelector(".map-label");
    if (datePanel) {
      this.resize.observe(datePanel);
      this.change.observe(datePanel, { attributes: true, attributeFilter: ["style", "hidden"] });
    }
  }

  update(markers) {
    let changed = false;
    for (const [id, { card, line, feature, summary }] of this.cards) {
      if (markers.some(item => item.feature === feature && item.summary === summary)) continue;
      card.remove();
      line.remove();
      this.cards.delete(id);
      changed = true;
    }
    for (const marker of markers) {
      if (this.cards.has(marker.feature.id)) continue;
      const item = makeCard(marker, this.open);
      this.cards.set(marker.feature.id, item);
      this.root.append(item.card);
      this.lines.append(item.line);
      changed = true;
    }
    if (changed) this.schedule();
  }

  studyMask(width, height) {
    // At overview zoom many consecutive survey vertices are subpixel. Skip
    // redundant points before projecting the outline into the 2D view.
    const spacing = 2 * 360 / (512 * 2 ** this.map.getZoom());
    const projected = this.rings.map(ring => {
      let last;
      const points = [];
      for (const coordinate of ring) {
        if (last && Math.abs(last[0] - coordinate[0]) + Math.abs(last[1] - coordinate[1]) < spacing) continue;
        points.push(this.map.project(coordinate));
        last = coordinate;
      }
      points.push(points[0]);
      return points;
    });
    return studyCoverage(width, height, projected);
  }

  layout() {
    if (!this.cards.size) return;
    const { width, height, left, top } = this.pane.getBoundingClientRect();
    const terrain = this.map.getTerrain();
    const items = [];
    for (const item of this.cards.values()) {
      const coordinates = item.feature.properties.coordinates;
      const { x, y } = this.map.project(coordinates);
      if (!(x >= 0 && x <= width && y >= 0 && y <= height)) {
        item.card.style.visibility = "hidden";
        item.line.removeAttribute("d");
        continue;
      }
      item.card.classList.remove("compact");
      item.point = { x, y };
      item.target = null;
      if (terrain) {
        // At zero tilt the vertical is viewed end-on. Avoid perspective drift
        // towards the edge of the screen when the camera is close to the ground.
        item.target = this.map.getPitch() < 1 ? item.point : terrainTarget(this.map.transform,
          maplibregl.MercatorCoordinate.fromLngLat(coordinates),
          this.map.queryTerrainElevation(coordinates) ?? 0, terrain.exaggeration);
      }
      items.push(item);
    }
    if (!items.length) return;
    const controlsHere = [...this.panel.querySelectorAll(controls),
      ...this.panel.parentElement.querySelectorAll(".map-note-editor, .wildfire-panel")];
    const obstacles = controlsHere.map(node => {
      const rect = node.getBoundingClientRect();
      return { x: rect.left - left, y: rect.top - top, w: rect.width, h: rect.height };
    }).filter(r => r.w && r.h && r.x < width && r.y < height && r.x + r.w > 0 && r.y + r.h > 0);

    if (!terrain) this.coverage ??= this.studyMask(width, height);
    const arrange = () => {
      for (const item of items) {
        item.w = item.card.offsetWidth;
        item.h = item.card.offsetHeight;
      }
      return placeCallouts(width, height, items, obstacles, this.coverage);
    };
    // Shorten the cards together in a busy pane. Keep the date, name and
    // accessible full summary. Only use icon buttons if those still cannot fit.
    this.root.classList.toggle("dense", items.length * 215 > 1.35 * (width + height));
    let boxes = arrange();
    if (boxes.some(box => !box) && !this.root.classList.contains("dense")) {
      this.root.classList.add("dense");
      boxes = arrange();
    }
    if (boxes.some(box => !box)) {
      items.forEach((item, index) => item.card.classList.toggle("compact", !boxes[index]));
      boxes = arrange();
    }
    items.forEach((item, index) => {
      const box = boxes[index];
      item.card.style.visibility = box ? "visible" : "hidden";
      if (!box) {
        item.line.removeAttribute("d");
        return;
      }
      item.previous = terrain ? null : box;
      item.card.style.transform = "translate(" + box.x + "px," + box.y + "px)";
      item.line.setAttribute("d", arrow(item.point, box));
    });
  }

  close() {
    cancelAnimationFrame(this.pending);
    this.resize.disconnect();
    this.change.disconnect();
    this.map.off("move", this.move);
    this.map.off("resize", this.move);
    this.map.off("terrain", this.move);
    this.map.off("sourcedata", this.terrain);
    this.root.remove();
    this.cards.clear();
  }
}
