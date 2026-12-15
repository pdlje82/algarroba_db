import React, { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import "./layer-hint.css";

function placeHint(anchor, bubble) {
  const box = anchor.getBoundingClientRect();
  const gap = 8;
  const maxLeft = window.innerWidth - bubble.offsetWidth - gap;
  const maxTop = window.innerHeight - bubble.offsetHeight - gap;
  const card = anchor.closest(".layer-status-card")?.getBoundingClientRect();
  const beside = card && card.right + gap <= maxLeft;
  const left = beside ? card.right + gap : Math.min(maxLeft, box.left + (box.width - bubble.offsetWidth) / 2);
  const above = box.top - bubble.offsetHeight - gap;
  const top = beside ? Math.min(maxTop, box.top + (box.height - bubble.offsetHeight) / 2)
    : above >= gap ? above : Math.min(maxTop, box.bottom + gap);
  bubble.style.left = Math.max(gap, left) + "px";
  bubble.style.top = Math.max(gap, top) + "px";
}

export function LayerHint({ as: Element = "div", className = "", hint, label, indicator = true, children, ...props }) {
  const host = useRef(null);
  const bubble = useRef(null);
  const [open, setOpen] = useState(false);

  useLayoutEffect(() => {
    if (!open) return;
    placeHint(host.current, bubble.current);
    const close = () => setOpen(false);
    const outside = (event) => {
      if (!host.current.contains(event.target)) close();
    };
    const escape = (event) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        close();
      }
    };
    document.addEventListener("keydown", escape, true);
    document.addEventListener("pointerover", outside);
    document.addEventListener("pointerdown", outside);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("keydown", escape, true);
      document.removeEventListener("pointerover", outside);
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open, hint]);

  const button = indicator && <button className="layer-hint-info" type="button"
    aria-label={"Explain " + label} aria-description={hint} aria-expanded={open}
    onFocus={(event) => {
      // Tabbing can scroll the panel under the pointer. Let that scroll finish
      // before placing the hint and listening for outside pointer movement.
      const button = event.currentTarget;
      if (button.matches(":focus-visible")) requestAnimationFrame(() => {
        if (button.matches(":focus-visible")) setOpen(true);
      });
    }}
    onBlur={() => setOpen(false)} onClick={() => setOpen((shown) => !shown)} />;

  // A definition group only permits dt and dd as direct children.
  const [term, ...definitions] = React.Children.toArray(children);
  return <Element {...props} className={"layer-hint " + className} ref={host}
    onPointerEnter={(event) => { if (event.pointerType !== "touch") setOpen(true); }}
    onPointerLeave={(event) => { if (event.pointerType !== "touch") setOpen(false); }}>
    {term?.type === "dt"
      ? <>{React.cloneElement(term, {}, term.props.children, button)}{definitions}</>
      : <>{children}{button}</>}
    {open && createPortal(<span className="layer-hint-bubble" ref={bubble}>{hint}</span>, document.body)}
  </Element>;
}
