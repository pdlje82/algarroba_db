import React from "react";

// The same shapes identify each kind of note in the menu, legend and map.
export function NoteSymbol({ region = false, name }) {
  const accessibility = name ? { role: "img", "aria-label": name } : { "aria-hidden": true };
  if (!region) return <svg {...accessibility} viewBox="0 0 22 29" width="22" height="29">
    <path d="M11 28C9 25 1 17 1 11a10 10 0 1 1 20 0c0 6-8 14-10 17Z" fill="#f2c463" stroke="#573d18" strokeWidth="1.3"/>
    <circle cx="11" cy="11" r="4" fill="white"/>
  </svg>;
  return <svg {...accessibility} viewBox="0 0 26 26" width="26" height="26">
    <rect x="1" y="1" width="24" height="24" rx="6" fill="#093437" stroke="#78eee5" strokeWidth="1.6"/>
    <path d="M6 9L18 6L20 16L10 20Z" fill="#2f8480" stroke="#8affef" strokeWidth="1.6" strokeLinejoin="round"/>
    <g fill="#e1fff9">
      <circle cx="6" cy="9" r="1.9"/><circle cx="18" cy="6" r="1.9"/>
      <circle cx="20" cy="16" r="1.9"/><circle cx="10" cy="20" r="1.9"/>
    </g>
  </svg>;
}
