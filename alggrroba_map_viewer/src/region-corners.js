import { useLayoutEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { notePoint, regionMeasure } from "./region-size.js";

const arrows = {ArrowLeft:[-1,0], ArrowRight:[1,0], ArrowUp:[0,-1], ArrowDown:[0,1]};

// Keep a drag local to the editor. Only the drop changes the draft and
// creates an undo step. Both map panes share the temporary outline.
export function useRegionCorners(points, mainMap, leftMap, moveCorner, saving) {
  const [drag, setDrag] = useState(null);
  const layers = useRef([]);
  const count = points?.length ?? 0;
  useLayoutEffect(() => {
    if (!count) return;
    const panes = [mainMap,leftMap].filter(Boolean).map(player => {
      const {map} = player;
      const markers = points.map((point,index) => {
        const element = document.createElement("button");
        element.type = "button";
        element.className = "region-handle";
        element.setAttribute("aria-label", "Move corner "+(index+1));
        element.title = "Drag corner "+(index+1)+" or use the arrow keys";
        const marker = new maplibregl.Marker({element, draggable:!saving, subpixelPositioning:true})
          .setLngLat(point).addTo(map);
        element.disabled = saving;
        // Keep receiving the release if the user drags past the map edge.
        element.addEventListener("pointerdown", event => {
          if (event.isPrimary && event.button === 0) element.setPointerCapture(event.pointerId);
        });
        marker.on("drag", () => setDrag({index, point:notePoint(marker.getLngLat())}));
        marker.on("dragend", () => {
          setDrag(null);
          moveCorner(index, notePoint(marker.getLngLat()));
        });
        element.addEventListener("keydown", event => {
          const delta = arrows[event.key];
          if (!delta || saving) return;
          event.preventDefault();
          event.stopPropagation();
          const {x,y} = map.project(marker.getLngLat());
          const step = event.shiftKey ? 10 : 1;
          moveCorner(index, notePoint(map.unproject([x+step*delta[0],y+step*delta[1]])));
        });
        return marker;
      });
      return {player,markers};
    });
    layers.current = panes;
    return () => {
      for (const {player,markers} of panes) {
        markers.forEach(marker => marker.remove());
        player.previewGeometry(null);
      }
      layers.current = [];
      setDrag(null);
    };
    // Keep handles mounted across drops and undo so keyboard focus survives.
  }, [count,mainMap,leftMap,moveCorner,saving]);

  useLayoutEffect(() => {
    if (!points) return;
    const outline = points.slice();
    if (drag) outline[drag.index] = drag.point;
    const geometry = {type:"Polygon",coordinates:[[...outline,outline[0]]]};
    for (const {player,markers} of layers.current) {
      player.previewGeometry(geometry);
      for (const [index,marker] of markers.entries()) {
        if (drag && drag.index !== index) continue;
        marker.getElement().classList.toggle("moving", !!drag);
        const {lng,lat} = marker.getLngLat();
        const target = outline[index];
        if (lng !== target[0] || lat !== target[1]) marker.setLngLat(target);
      }
    }
  }, [points,drag,mainMap,leftMap,saving]);

  // Rotate the open ring so the moving corner is last. This reuses the
  // drawing calculation and keeps the fixed edges cached during a drag.
  const index = drag?.index;
  const measure = useMemo(() => points && regionMeasure(index == null ? points :
    [...points.slice(index+1), ...points.slice(0,index)]), [points,index]);
  return {moving:index, size:measure?.(drag?.point)};
}
