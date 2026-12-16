import React, { useEffect, useMemo, useRef, useState } from "react";
import { stillView, drawFrame } from "./playback-cache.js";
import { tileUrl } from "./map-player.js";
import { imageryZoom, previewImageryUrl } from "./online-imagery.js";

// Keep the photographic reference independent of date changes and the local playback cache.
export function ImageryPreview({ manifest, opacity, onError }) {
  const canvas = useRef(null);
  const view = useMemo(() => stillView(manifest.bounds, manifest.boundary), [manifest]);
  useEffect(() => {
    const controller = new AbortController();
    const context = canvas.current.getContext("2d");
    context.save();
    if (view.path) context.clip(new Path2D(view.path), "evenodd");
    drawFrame(context, view, imageryZoom, previewImageryUrl, controller.signal, "default").catch(() => {
      if (!controller.signal.aborted) onError();
    });
    return () => { controller.abort(); context.restore(); };
  }, [view, onError]);
  return <canvas className="raster-preview" aria-label="Online satellite imagery" ref={canvas}
    width={view.width} height={view.height} style={{ opacity: opacity / 100 }} />;
}

// Only mounted when the browser cannot create a WebGL context. This is a
// north-up still of the selected layer, without terrain or interactive tools.
export function RasterPreview({ archive, manifest, frame, showDataAge }) {
  const canvas = useRef(null);
  const view = useMemo(() => stillView(manifest.bounds, manifest.boundary), [manifest]);
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  const tooLarge = frame?.minZoom > view.level + 2;
  useEffect(() => {
    if (!frame || tooLarge) return;
    const controller = new AbortController();
    const { signal } = controller;
    const node = canvas.current;
    // Compose before scaling. Individual scaled SVG tiles have visible seams.
    node.width = view.width;
    node.height = view.height;
    const context = node.getContext("2d");
    const boundary = view.path && new Path2D(view.path);
    if (boundary) {
      context.save();
      context.clip(boundary, "evenodd");
    }
    setFailed(false);
    drawFrame(context, view, frame, (item,z,x,y) =>
      tileUrl(archive, manifest.revision, item, `${z}/${x}/${y}`, showDataAge), signal).then(() => {
      if (signal.aborted || !boundary) return;
      context.restore();
      context.strokeStyle = "#e8d39f";
      context.lineWidth = 1.5;
      context.stroke(boundary);
    }).catch(() => { if (!signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [archive, manifest.revision, frame, view, tooLarge, showDataAge, attempt]);
  if (!frame) return <div className="map-status">No map for this date.</div>;
  // Avoid requests for a full region at a source's native detail zoom.
  if (tooLarge) return <div className="map-status">This map requires the interactive view.</div>;
  return <>
    <canvas className="raster-preview" ref={canvas} role="img" aria-label={`Map preview · ${frame.captured}`} />
    {failed && <div className="map-status" role="alert">Some preview tiles could not be loaded.
      <button style={{pointerEvents:"auto"}} onClick={() => retry(n => n + 1)}>Retry preview</button></div>}
  </>;
}
