import React, { useEffect, useRef } from "react";
import "./map-toolbar.css";

function PlacesMenu({ places, locate }) {
  const menu = useRef(null);
  const trigger = useRef(null);

  useEffect(() => {
    function closeOutside(event) {
      if (menu.current?.open && !menu.current.contains(event.target)) {
        menu.current.open = false;
      }
    }

    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, []);

  function closeMenu() {
    menu.current.open = false;
    trigger.current.focus({ preventScroll: true });
  }

  return <details className="map-toolbar-places" ref={menu}
    onBlur={(event) => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
    }}
    onKeyDown={(event) => {
      if (event.key === "Escape" && event.currentTarget.open) {
        event.stopPropagation();
        closeMenu();
      }
    }}>
    <summary ref={trigger}>Places <span className="map-toolbar-chevron" aria-hidden="true" /></summary>
    <ul className="map-toolbar-place-list">
      {places.map((place) => <li key={place.label}>
        <button type="button" onClick={() => {
          closeMenu();
          locate(place);
        }}>{place.label}</button>
      </li>)}
    </ul>
  </details>;
}

export function MapToolbar({
  bookmarks = [], fit, locate, terrain, notesMenu, compare, toggleCompare, compareDisabled, layerCompare, boundaryPreview, children,
}) {
  const [more, setMore] = React.useState(false);
  return <div className="map-toolbar" role="group" aria-label="Map controls" data-more={more}>
    <div className="map-toolbar-row">
      <div className="map-toolbar-nav" role="group" aria-label="Map navigation">
        <button className="map-toolbar-fit" type="button" onClick={fit}>
          <span className="map-toolbar-fit-icon" aria-hidden="true">⌖</span> Fit area
        </button>
        {bookmarks.length > 0 && <>
          <span className="map-toolbar-divider" aria-hidden="true" />
          <PlacesMenu places={bookmarks} locate={locate} />
        </>}
        {terrain}
      </div>
      <button className="compact-tools" type="button" aria-label="More map controls" aria-expanded={more}
        onClick={() => setMore(!more)}>•••</button>
      <div className="map-toolbar-actions">
        {notesMenu}
        {layerCompare}
        {!boundaryPreview && <button className="map-toolbar-compare" type="button" onClick={toggleCompare}
          aria-pressed={compare} disabled={compareDisabled}>
          <span className="map-toolbar-compare-icon" aria-hidden="true">◫</span> Compare dates
        </button>}
      </div>
    </div>
    {!boundaryPreview && <div className="map-toolbar-options">{children}</div>}
  </div>;
}
