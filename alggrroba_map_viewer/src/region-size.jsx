import React, { useEffect, useMemo, useState } from "react";
import { number } from "./eco.js";
import grid from "./lidar-grid.json" with { type: "json" };
import { notePoint, regionMeasure } from "./region-size.js";
import "./region-size.css";

function useNextCorner(points, mainMap, leftMap, saving) {
  const [next,setNext] = useState(null);
  useEffect(() => {
    if (!points.length || saving) return;
    const players = [mainMap,leftMap].filter(Boolean);
    let frame, pending;
    function show(point) {
      const edges = point && (points.length === 1 ? [points[0],point] : [points.at(-1),point,points[0]]);
      for (const player of players) player.previewCorner(edges);
      setNext(point);
    }
    function clear() {
      cancelAnimationFrame(frame);
      frame = null;
      show(null);
    }
    function move(event) {
      if (event.originalEvent?.buttons || event.target.isMoving()) return;
      pending = event.lngLat;
      if (frame != null) return;
      frame = requestAnimationFrame(() => {
        frame = null;
        const point = notePoint(pending);
        show(points.some(([x,y])=>x===point[0] && y===point[1]) ? null : point);
      });
    }
    for (const {map} of players) {
      map.on("mousemove",move);
      map.on("movestart",clear);
      map.on("mousedown",clear);
      map.getCanvas().addEventListener("mouseleave",clear);
    }
    return () => {
      clear();
      for (const {map,closed} of players) {
        if (closed) continue;
        map.off("mousemove",move);
        map.off("movestart",clear);
        map.off("mousedown",clear);
        map.getCanvas().removeEventListener("mouseleave",clear);
      }
    };
  }, [points,mainMap,leftMap,saving]);
  return next;
}

function Limit({label, value, limit, unit=""}) {
  const over = value > limit;
  const delta = value == null ? "" : number(Math.abs(value-limit)) + unit + (over ? " over" : " left");
  return <div className="region-limit" data-over={over}>
    <div>{label} <strong>{delta}</strong></div>
    <div>{number(value)} / {number(limit)}{unit}</div>
    <div className="region-capacity" aria-hidden="true">
      <span style={{width:Math.min(100,100*(value || 0)/limit)+"%"}}/>
    </div>
  </div>;
}

export function RegionSize({points,mainMap,leftMap,saving,edit}) {
  const adjusting = !!edit;
  const next = useNextCorner(points,mainMap,leftMap,saving || adjusting);
  const measure = useMemo(()=>adjusting ? null : regionMeasure(points),[points,adjusting]);
  const result = adjusting ? edit.size : measure(next);
  const box = result?.grid;
  const side = grid.maxSideCells*grid.step;
  const area = result?.squareMetres;
  const surface = result?.invalid ? "Edges cross" : !area ? "Area —" :
    area < 10000 ? number(area,1)+" m²" : number(area/10000,2)+" ha";
  const label = adjusting ? (edit.moving == null ? "Region" : "Corner "+(edit.moving+1)) : next ? "Next corner" : "Placed";
  return <div className="region-size" role="group" aria-label="Region size" data-preview={!!next || edit?.moving != null}>
    <div className="region-footprint">
      <div><span>{label}</span> <b>{surface}</b>
        {result && <span title="Width east to west × height north to south, before margins">
          {number(result.width,0)} × {number(result.height,0)} m
        </span>}</div>
      <div data-over={box && !box.fits}>
        {grid.step} m terrain{box && <strong>{box.fits ? " · Fits" : " · Over limit"}</strong>}
        {" · +"+grid.margin+" m each side"}
      </div>
    </div>
    <Limit label="Grid cells" value={box?.cells} limit={grid.maxCells}/>
    <Limit label="Width" value={box?.width} limit={side} unit=" m"/>
    <Limit label="Height" value={box?.height} limit={side} unit=" m"/>
  </div>;
}
