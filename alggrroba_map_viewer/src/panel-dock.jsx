import React, { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";

function mediaQuery(condition) {
  const query = window.matchMedia(condition);
  return {
    matches: () => query.matches,
    subscribe(callback) {
      query.addEventListener("change", callback);
      return () => query.removeEventListener("change", callback);
    },
  };
}

const portrait = mediaQuery("(orientation: portrait)");
const narrow = mediaQuery("(max-width: 825px)");
const short = mediaQuery("(orientation: landscape) and (max-height: 660px)");
const tight = mediaQuery("(max-height: 960px)");

export function usePanelDocks(saved, save, tool) {
  // When opposing panels would cover one another, expand just the last one used.
  const [front, setFront] = useState("layersDock");
  const vertical = useSyncExternalStore(portrait.subscribe, portrait.matches);
  const narrowScreen = useSyncExternalStore(narrow.subscribe, narrow.matches);
  const shortScreen = useSyncExternalStore(short.subscribe, short.matches);
  const tightScreen = useSyncExternalStore(tight.subscribe, tight.matches);
  // Temporarily free the top and bottom bands for a tool on a short screen.
  // Reopening either panel is still possible and doesn't change its saved edge.
  const [reopened, setReopened] = useState(null);
  const compact = tightScreen && !!tool;
  useEffect(() => setReopened(null), [compact, tool]);
  function panel(name, key, side, band) {
    const choice = [side, band].includes(saved[key]) ? saved[key] : "automatic";
    const dock = choice === "automatic" ? (vertical ? band : side) : choice;
    const activate = () => { setFront(key); if (compact) setReopened(key); };
    const handle = <DockHandle name={name} side={side} band={band} choice={choice}
      onChange={value => { activate(); save({ [key]: value }); }} />;
    const folded = compact && reopened !== key && (dock === band || shortScreen);
    return { dock, handle, activate, folded, front: front === key };
  }
  const layers = panel("map layers", "layersDock", "left", "top");
  const details = panel("layer details", "detailsDock", "right", "bottom");
  const single = (narrowScreen && layers.dock === "left" && details.dock === "right") ||
    (shortScreen && layers.dock === "top" && details.dock === "bottom");
  return { layers, details, single };
}

const label = edge => edge[0].toUpperCase() + edge.slice(1);

// A drop over the map centre cancels. In a corner choose the nearer edge.
function target(rect, x, y, side, band) {
  const dx = side === "left" ? x - rect.left : rect.right - x;
  const dy = band === "top" ? y - rect.top : rect.bottom - y;
  const nearSide = dx <= Math.min(230, rect.width * .25);
  const nearBand = dy <= Math.min(165, rect.height * .25);
  if (nearSide && (!nearBand || dx < dy)) return side;
  return nearBand ? band : null;
}

function DockHandle({ name, side, band, choice, onChange }) {
  const button = useRef(null);
  const menu = useRef(null);
  const menuId = React.useId();
  const pointer = useRef(null);
  const skipClick = useRef(false);
  const [preview, setPreview] = useState(null);

  function cancel() {
    pointer.current = null;
    setPreview(null);
  }

  useEffect(() => {
    // A quick drag can start a browser fling and swallow the next tap. Only
    // intercept touch movement on this grip, leaving the scroll panes alone.
    const grip = button.current;
    function preventFling(event) {
      if (event.cancelable) event.preventDefault();
    }
    function escape(event) {
      if (event.key !== "Escape") return;
      if (pointer.current) {
        skipClick.current = true;
        cancel();
      } else if (menu.current?.matches(":popover-open")) {
        menu.current.hidePopover();
        button.current.focus();
      } else return;
      event.preventDefault();
      event.stopPropagation();
    }
    function dismiss() {
      if (pointer.current) skipClick.current = true;
      cancel();
      menu.current?.hidePopover();
    }
    grip.addEventListener("touchmove", preventFling, { passive: false });
    window.addEventListener("keydown", escape, true);
    window.addEventListener("blur", dismiss);
    window.addEventListener("resize", dismiss);
    return () => {
      grip.removeEventListener("touchmove", preventFling);
      window.removeEventListener("keydown", escape, true);
      window.removeEventListener("blur", dismiss);
      window.removeEventListener("resize", dismiss);
    };
  }, []);

  function start(event) {
    if (!event.isPrimary || event.button !== 0 || pointer.current) return;
    const rect = event.currentTarget.closest(".eco-workspace").getBoundingClientRect();
    pointer.current = { id: event.pointerId, x: event.clientX, y: event.clientY, rect };
    skipClick.current = false;
    event.currentTarget.setPointerCapture(event.pointerId);
  }
  function move(event) {
    const drag = pointer.current;
    if (!drag || drag.id !== event.pointerId) return;
    if (!skipClick.current && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 6) return;
    skipClick.current = true;
    const edge = target(drag.rect, event.clientX, event.clientY, side, band);
    if (drag.edge === edge) return;
    drag.edge = edge;
    setPreview({ rect: drag.rect, edge });
  }
  function finish(event) {
    const drag = pointer.current;
    if (!drag || drag.id !== event.pointerId) return;
    cancel();
    if (!skipClick.current) return;
    const edge = target(drag.rect, event.clientX, event.clientY, side, band);
    if (!edge) return;
    // Let the browser finish the touch sequence before moving the focused handle.
    if (event.pointerType === "touch") requestAnimationFrame(() => onChange(edge));
    else onChange(edge);
  }
  function open(event) {
    event.preventDefault();
    if (skipClick.current && event.detail) return;
    const el = menu.current;
    if (el.matches(":popover-open")) return el.hidePopover();
    const rect = event.currentTarget.getBoundingClientRect();
    el.showPopover();
    el.style.left = Math.max(6, Math.min(rect.left, innerWidth - el.offsetWidth - 6)) + "px";
    el.style.top = (rect.bottom + el.offsetHeight + 10 < innerHeight ? rect.bottom + 5 :
      Math.max(6, rect.top - el.offsetHeight - 5)) + "px";
    el.querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
  }
  return <>
    <button ref={button} className="dock-handle" type="button" aria-label={"Move " + name} popoverTarget={menuId}
      title={"Drag " + name + " to the " + side + " or " + band + ". Click for placement options."}
      onClick={open} onPointerDown={start} onPointerMove={move} onPointerUp={finish}
      onPointerCancel={cancel} onLostPointerCapture={cancel}>
      <svg width="14" height="18" viewBox="0 0 14 18" fill="currentColor" aria-hidden="true">
        <circle cx="4" cy="3" r="1.5"/><circle cx="10" cy="3" r="1.5"/>
        <circle cx="4" cy="9" r="1.5"/><circle cx="10" cy="9" r="1.5"/>
        <circle cx="4" cy="15" r="1.5"/><circle cx="10" cy="15" r="1.5"/>
      </svg>
    </button>
    {createPortal(<div ref={menu} id={menuId} className="dock-options" popover="auto" role="group" aria-label={"Position of " + name}>
      <strong>Move {name}</strong>
      {[side, band, "automatic"].map(edge =>
        <button key={edge} type="button" aria-pressed={choice === edge} onClick={() => {
          menu.current.hidePopover();
          button.current.focus({ preventScroll: true });
          onChange(edge);
        }}><i data-edge={edge} aria-hidden="true"/>{label(edge)}</button>)}
    </div>, document.body)}
    {preview && createPortal(<div className="dock-preview" aria-hidden="true" style={{
      top: preview.rect.top, left: preview.rect.left, width: preview.rect.width, height: preview.rect.height,
    }}>{[side, band].map(edge =>
      <div key={edge} data-edge={edge} data-active={preview.edge === edge}><span>{label(edge)}</span></div>)}
    </div>, document.body)}
  </>;
}
