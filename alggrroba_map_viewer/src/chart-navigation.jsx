import React, { useEffect, useRef, useState } from "react";
import { fullAxis, panAxis, plotZone, revealValue, zoomAxis } from "./chart-window.js";
import "./chart-navigation.css";

const directions = "Drag the bottom axis right to zoom in or left to zoom out. Drag the left axis up to zoom in or down to zoom out. Drag inside the zoomed plot to pan. Press 0 to reset.";

// A time axis can be shared across several plots. Each unit gets its own
// vertical window, shared too when comparing two heatmaps of the same bins.
export function useChartView(scope) {
  const [axes, setAxes] = useState({});
  useEffect(() => setAxes({}), [scope]);
  return {
    x: axes.x || fullAxis,
    y: key => axes[key] || fullAxis,
    zoomed: Object.values(axes).some(a => a.span < 1),
    reset: () => setAxes({}),
    update: changes => setAxes(prev => ({...prev, ...changes})),
    reveal: (key, value) => setAxes(prev => {
      const current = prev[key] || fullAxis;
      const next = revealValue(current, value);
      return next === current ? prev : {...prev, [key]:next};
    }),
  };
}

export function ChartNavigation({nav}) {
  return <div className="chart-navigation">
    <span title={directions}>Drag axes to zoom · Drag plot to pan</span>
    <button type="button" disabled={!nav.zoomed} onClick={nav.reset}
      title="Show the full chart (0)">Reset zoom</button>
  </div>;
}

export function usePlotDrag(nav, bounds) {
  const {left, right, top, bottom, count, yKey, levels, onHover, onSelect} = bounds;
  const x = nav.x, y = nav.y(yKey);
  const gesture = useRef(null);
  const suppressClick = useRef(false);
  const frame = useRef(0);
  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  function pointer(event) {
    const rect = event.currentTarget.getBoundingClientRect();
    const u = event.clientX - rect.left, v = event.clientY - rect.top;
    return {u, v, zone:plotZone(u, v, bounds)};
  }

  function begin(event) {
    if (!event.isPrimary || event.button !== 0 || gesture.current) return;
    const {u, v, zone} = pointer(event);
    suppressClick.current = zone !== "plot";
    if (!zone) return;
    const width = Math.max(1, right-left), height = Math.max(1, bottom-top);
    gesture.current = {
      id:event.pointerId, zone, x, y, width, height, startX:event.clientX, startY:event.clientY,
      anchorX:(u-left)/width, anchorY:(bottom-v)/height,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function move(event) {
    const g = gesture.current;
    if (!g) {
      const {zone} = pointer(event);
      if (event.currentTarget.dataset.zone !== (zone || "")) event.currentTarget.dataset.zone = zone || "";
      if (zone === "plot") onHover(event);
      return;
    }
    if (event.pointerId !== g.id) return;
    const dx = event.clientX - g.startX, dy = g.startY - event.clientY;
    if (!g.moved && Math.hypot(dx,dy) < 4) return;
    g.moved = true;
    suppressClick.current = true;
    event.currentTarget.dataset.zone = g.zone === "plot" ? "pan" : g.zone;
    // Work from the initial domain, not the last rendered frame. Fast or
    // coalesced pointer events then give exactly the same endpoint.
    const changes = g.zone === "x"
      ? {x:zoomAxis(g.x, g.anchorX, dx / Math.min(175, g.width*.32), 2/count)}
      : g.zone === "y"
        ? {[yKey]:zoomAxis(g.y, g.anchorY, dy / Math.min(110, Math.max(48, g.height*.65)), 1/(levels || 40))}
        : {x:panAxis(g.x, dx/g.width), [yKey]:panAxis(g.y, dy/g.height)};
    cancelAnimationFrame(frame.current);
    if (event.type === "pointerup") nav.update(changes);
    else frame.current = requestAnimationFrame(() => nav.update(changes));
  }

  function finish(event) {
    const g = gesture.current;
    if (!g || g.id !== event.pointerId) return;
    if (event.type === "pointerup") move(event);
    else suppressClick.current = true;
    gesture.current = null;
    event.currentTarget.dataset.zone = pointer(event).zone || "";
  }

  return {
    "data-x-start":x.start, "data-x-span":x.span, "data-y-start":y.start, "data-y-span":y.span,
    "aria-description":directions,
    onPointerDown:begin, onPointerMove:move, onPointerUp:finish,
    onPointerCancel:finish, onLostPointerCapture:finish,
    onClick(event) {
      if (!suppressClick.current && pointer(event).zone === "plot") onSelect(event);
    },
    onDoubleClick(event) {
      if (["x","y"].includes(pointer(event).zone)) nav.reset();
    },
  };
}
