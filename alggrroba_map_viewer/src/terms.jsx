import React, { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { glossary, splitTerms } from "./glossary.js";
import "./terms.css";

// Limit matching to viewer copy. Never rewrite map canvases, form values,
// attributes, paths or user-entered notes. Controls keep their own click action.
export function terms(text, passive = false) {
  if (typeof text !== "string") return text;
  const parts = splitTerms(text);
  if (parts.length === 1) return text;
  return parts.map((part, i) => i % 2
    ? <Term key={i + part} token={part} passive={passive} />
    : part);
}

export function hintTerms(text) {
  return terms(text, true);
}

function Term({ token, passive }) {
  const { name, description, url } = glossary.get(token);
  const [open, setOpen] = useState(false);
  const anchor = useRef(null);
  const bubble = useRef(null);
  const timer = useRef(null);

  useLayoutEffect(() => {
    if (!open) return;
    const node = anchor.current;
    const box = node.getBoundingClientRect();
    const card = bubble.current;
    const gap = 7;
    // Keep dense source descriptions readable on wide screens. For controls
    // the bubble stays near the pointer so its reference remains reachable.
    const panel = !passive && node.closest(".layer-status-card, .import-panel, .wildfire-panel")?.getBoundingClientRect();
    const maxX = window.innerWidth - card.offsetWidth - gap;
    const maxY = window.innerHeight - card.offsetHeight - gap;
    const beside = panel && (panel.right + gap <= maxX || panel.left >= card.offsetWidth + 2 * gap);
    const left = beside ? (panel.right + gap <= maxX ? panel.right + gap : panel.left - card.offsetWidth - gap)
      : box.left + (box.width - card.offsetWidth) / 2;
    const above = box.top - card.offsetHeight - gap;
    const top = beside ? box.top + (box.height - card.offsetHeight) / 2 : above >= gap ? above : box.bottom + gap;
    card.style.left = Math.max(gap, Math.min(left, maxX)) + "px";
    card.style.top = Math.max(gap, Math.min(top, maxY)) + "px";

    const close = () => setOpen(false);
    function outside(event) {
      if (node.contains(event.target) || card.contains(event.target)) return;
      // Let the pointer cross the gap to a control’s reference link.
      if (event.type !== "pointerover" || event.target.closest?.(".map-term")) close();
    }
    function escape(event) {
      if (event.key !== "Escape") return;
      if (node === document.activeElement) event.stopPropagation();
      close();
    }
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("pointerover", outside, true);
    document.addEventListener("focusin", outside);
    window.addEventListener("keydown", escape, true);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      clearTimeout(timer.current);
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("pointerover", outside, true);
      document.removeEventListener("focusin", outside);
      window.removeEventListener("keydown", escape, true);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open, passive]);

  const props = {
    ref: anchor, className: "map-term", "aria-description": name + ". " + description,
    onPointerEnter(event) {
      if (event.pointerType === "touch") return;
      clearTimeout(timer.current);
      setOpen(true);
    },
    onPointerLeave(event) {
      if (event.pointerType === "touch") return;
      timer.current = setTimeout(() => setOpen(false), passive ? 200 : 0);
    },
    onFocus(event) { if (event.currentTarget.matches(":focus-visible")) setOpen(true); },
    onBlur() { setOpen(false); },
    onClick(event) {
      // On touchscreens a first tap previews the definition, a second follows the link.
      if (!passive && !open && event.nativeEvent.pointerType === "touch") {
        event.preventDefault();
        setOpen(true);
      } else setOpen(false);
    },
  };
  return <>
    {passive ? <abbr {...props}>{token}</abbr>
      : <a {...props} href={url} target="_blank" rel="noopener noreferrer">{token}</a>}
    {open && createPortal(<div ref={bubble} className="term-definition" role={passive ? "definition" : "tooltip"}
      onPointerEnter={() => clearTimeout(timer.current)} onPointerLeave={() => setOpen(false)}>
      <strong><b>{token}</b>{name}</strong>
      {description}
      {passive ? <a href={url} target="_blank" rel="noopener noreferrer"
        onClick={(event) => event.stopPropagation()}>Open reference ↗</a>
        : <small>Select {token} to open the reference ↗</small>}
    </div>, document.body)}
  </>;
}
