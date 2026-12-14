import React, { useEffect, useRef, useState } from "react";

const inset = 8;
const arrowSteps = { ArrowLeft: [-12, 0], ArrowRight: [12, 0], ArrowUp: [0, 12], ArrowDown: [0, -12] };

function readPosition(panel) {
  return {
    left: panel.offsetLeft,
    bottom: panel.parentElement.clientHeight - panel.offsetTop - panel.offsetHeight,
  };
}

function withinMap(panel, { left, bottom }) {
  const map = panel.parentElement;
  return {
    left: Math.max(inset, Math.min(left, map.clientWidth - panel.offsetWidth - inset)),
    bottom: Math.max(inset, Math.min(bottom, map.clientHeight - panel.offsetHeight - inset)),
  };
}

export function MapDatePanel({ children, className = "", hidden = false }) {
  const element = useRef(null);
  const drag = useRef(null);
  const [position, setPosition] = useState(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    const panel = element.current;
    const observer = new ResizeObserver(() => {
      if (panel.hidden) return;
      setPosition((previous) => {
        if (!previous) return previous;
        const next = withinMap(panel, previous);
        return next.left === previous.left && next.bottom === previous.bottom ? previous : next;
      });
    });
    observer.observe(panel);
    observer.observe(panel.parentElement);
    return () => observer.disconnect();
  }, []);

  function startDrag(event) {
    if (!event.isPrimary || event.button !== 0 || event.target.closest("label, select, a")) return;
    const panel = event.currentTarget;
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, ...readPosition(panel) };
    panel.setPointerCapture(event.pointerId);
    setDragging(true);
  }

  function moveDrag(event) {
    const start = drag.current;
    if (start?.id !== event.pointerId) return;
    setPosition(withinMap(event.currentTarget, {
      left: start.left + event.clientX - start.x,
      bottom: start.bottom + start.y - event.clientY,
    }));
  }

  function stopDrag(event) {
    if (drag.current?.id !== event.pointerId) return;
    drag.current = null;
    setDragging(false);
  }

  function moveWithKeys(event) {
    const step = arrowSteps[event.key];
    if (!step && event.key !== "Home") return;
    event.preventDefault();
    if (!step) {
      setPosition(null);
      return;
    }
    const panel = element.current;
    const start = readPosition(panel);
    setPosition(withinMap(panel, { left: start.left + step[0], bottom: start.bottom + step[1] }));
  }

  return <div ref={element} className={"map-label " + className} style={position ?? undefined} hidden={hidden}
    data-dragging={dragging || undefined} onPointerDown={startDrag} onPointerMove={moveDrag}
    onPointerUp={stopDrag} onPointerCancel={stopDrag} onLostPointerCapture={stopDrag}>
    {children}
    <button type="button" className="map-label-grip" aria-label="Move date panel"
      title="Drag to move. Use arrow keys when focused, or Home to reset." onKeyDown={moveWithKeys} />
  </div>;
}
