import React, { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { areaText, boundsOf, fitBounds, footprintText, zoomAt } from "./study-area.js";

// Prefer a few geographic anchors when zoomed out. Labels identify the
// municipality, not the position of its town hall.
const anchors = ["almeria", "tabernas", "trevelez", "sorbas", "nijar", "adra", "bacares", "laujar de andarax", "el ejido", "gergal"];
function visibleLabels(items, view, width, height, highlight) {
  const taken = [];
  const labels = [];
  for (const item of items) {
    const x = width / 2 + (item.center[0] - view.x) * view.scale;
    const y = height / 2 + (item.center[1] - view.y) * view.scale;
    const major = anchors.includes(item.key);
    const radius = item.name.length * 3.6 + 7;
    if (x < radius || x + radius > width || y < 16 || y > height - 19) continue;
    if (x + radius > width - 52 && y < 130) continue;
    if (!major && Math.sqrt(item.area) * 1000 * view.scale < radius * 1.8) continue;
    if (taken.some(p => Math.abs(x - p.x) < p.radius + radius && Math.abs(y - p.y) < 21)) continue;
    taken.push({ x, y, radius });
    if (item.id === highlight) continue;
    labels.push(<text key={item.id} x={x} y={y} className={major ? "major" : ""}>{item.name}</text>);
  }
  return labels;
}

export const StudyMap = forwardRef(function StudyMap({ data, ids, toggle, active, focus, selected }, ref) {
  const svg = useRef(null);
  const drag = useRef(null);
  const [size, setSize] = useState({ width: 1, height: 1 });
  const { width, height } = size;
  const [camera, setCamera] = useState(null);
  const [showOutline, setShowOutline] = useState(true);
  const [labels, setLabels] = useState(true);
  const [home] = useState(() => boundsOf(selected.length ? selected : data.items));
  const island = data.items.find(m => m.islandBounds);
  const all = useMemo(() => boundsOf(data.items), [data]);
  const ranked = useMemo(() => {
    const rank = item => anchors.includes(item.key) ? 1e5 - anchors.indexOf(item.key) : item.area;
    return [...data.items].sort((a, b) => rank(b) - rank(a));
  }, [data]);
  const view = camera || fitBounds(home, width, height);
  const minimum = fitBounds(all, width, height).scale * .9;
  const fit = bounds => setCamera(fitBounds(bounds, width, height));
  useImperativeHandle(ref, () => ({ fit: items => fit(boundsOf(items)) }));

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width && height) setSize({ width, height });
    });
    observer.observe(svg.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const map = svg.current;
    function wheel(event) {
      event.preventDefault();
      const rect = map.getBoundingClientRect();
      const power = Math.max(-1, Math.min(1, -event.deltaY * (event.deltaMode ? .2 : .002)));
      setCamera(current => zoomAt(current || fitBounds(home, width, height), 2 ** power,
        event.clientX - rect.left - width / 2, event.clientY - rect.top - height / 2, minimum));
    }
    map.addEventListener("wheel", wheel, { passive: false });
    return () => map.removeEventListener("wheel", wheel);
  }, [width, height, minimum, home]);

  function pointerDown(event) {
    if (!event.isPrimary || event.button !== 0) return;
    drag.current = { id: event.target.dataset.id, x: event.clientX, y: event.clientY, view };
    svg.current.setPointerCapture(event.pointerId);
  }
  function pointerMove(event) {
    const d = drag.current;
    if (!d || !event.isPrimary) return;
    const dx = event.clientX - d.x, dy = event.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 5) return;
    d.moved = true;
    focus(null);
    const { x, y, scale } = d.view;
    setCamera({ x: x - dx / scale, y: y - dy / scale, scale });
  }
  function pointerUp(event) {
    if (!event.isPrimary) return;
    const d = drag.current;
    drag.current = null;
    if (d?.id && !d.moved) toggle(d.id);
  }

  const scaleKm = [50, 20, 10, 5, 2, 1, .5, .2].find(km => km * 1000 * view.scale <= 105) ?? .2;
  const toScreen = ([x, y]) => [(x - view.x) * view.scale + width / 2, (y - view.y) * view.scale + height / 2];
  const [ax, ay] = active ? toScreen(active.center) : [0, 0];
  const zoom = factor => setCamera(zoomAt(view, factor, 0, 0, minimum));
  return <section className="study-map" aria-label="Municipality map">
    <div className="study-map-actions">
      <button onClick={() => fit(boundsOf(selected))} disabled={!selected.length}>Fit selection</button>
      <button onClick={() => fit(all)}>Show all</button>
      <span className="study-spacer" />
      {data.outline && <label><input type="checkbox" checked={showOutline}
        onChange={event => setShowOutline(event.target.checked)} /><i /> Monthly NDVI footprint</label>}
      <label><input type="checkbox" checked={labels} onChange={event => setLabels(event.target.checked)} /> Names</label>
    </div>
    <div className="study-canvas">
      <svg ref={svg} aria-label="Select municipalities by clicking the map or using the checklist" role="img"
        onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp}
        onLostPointerCapture={() => { drag.current = null; }}
        onPointerLeave={() => focus(null)}
        onPointerOver={e => { if (!drag.current) focus(e.target.dataset.id || null); }}>
        <g transform={'translate(' + width / 2 + ' ' + height / 2 + ') scale(' + view.scale + ') translate(' + -view.x + ' ' + -view.y + ')'}>
          {data.items.map(item => <path key={item.id} d={item.path} data-id={item.id} data-name={item.name}
            className={ids.has(item.id) ? "selected" : ""} />)}
          {showOutline && data.outline && <path d={data.outline} className="study-outline" />}
          {active && <path d={active.path} className="study-highlight" />}
        </g>
        {labels && <g className="study-map-labels">{visibleLabels(ranked, view, width, height, active?.id)}</g>}
      </svg>
      {active && <div className="study-tip" style={{ left: Math.max(10, Math.min(width - 218, ax - 104)),
        top: Math.min(height - 79, Math.max(8, ay > 90 ? ay - 82 : ay + 15)) }}>
        <strong>{active.name}</strong> · {active.province}<br />
        {ids.has(active.id) ? "Selected" : "Unselected"} · {active.proposed ? "In proposal" : "Neighbour"}<br />
        {areaText(active.area)} · {footprintText(active.coverage)} {active.coverage === 0 ? "footprint" : "overlap"}
      </div>}
      <div className="study-map-zoom">
        <button aria-label="Zoom in" onClick={() => zoom(1.6)}>+</button>
        <button aria-label="Zoom out" onClick={() => zoom(1 / 1.6)}>−</button>
        <button aria-label="Reset preview view" title="Reset preview view" onClick={() => setCamera(null)}>⌂</button>
      </div>
      <span className="study-distance" style={{ width: scaleKm * 1000 * view.scale }}>{scaleKm < 1 ? scaleKm * 1000 + " m" : scaleKm + " km"}</span>
      <div className="study-map-key"><span>Selected</span><span>Unselected</span></div>
    </div>
    <div className="study-credit">
      <span>Drag to pan · Scroll to zoom</span>
      {island && <button onClick={() => fit(island.islandBounds)} title="An offshore part of Almería municipality">Isla de Alborán ↗</button>}
      <a href={data.source} target="_blank" rel="noreferrer">Simplified boundaries © IGN/CNIG · {data.date}</a>
    </div>
  </section>;
});
