import { useEffect, useRef, useState } from "react";
import { TERRAIN_DEFAULTS } from "./TerrainControls.jsx";
import { validFocalLength } from "./camera-lens.js";
import { useOsmPreferences } from "./use-osm-preferences.js";

const endpoint = "/api/terrain/andarax";
const preferences = "algarroba.terrain.v1";

function initialSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(preferences));
    if (saved && Number.isFinite(saved.exaggeration) && saved.exaggeration >= 1 && saved.exaggeration <= 10 &&
        Number.isFinite(saved.intensity) && saved.intensity >= 0 && saved.intensity <= 1 &&
        typeof saved.shading === "boolean" && ["smooth", "detail"].includes(saved.quality)) {
      const focalLength = validFocalLength(saved.focalLength) ? saved.focalLength : TERRAIN_DEFAULTS.focalLength;
      const shading2D = saved.shading2D !== false;
      const intensity2D = Number.isFinite(saved.intensity2D) && saved.intensity2D >= 0 && saved.intensity2D <= 1
        ? saved.intensity2D : TERRAIN_DEFAULTS.intensity2D;
      const ground = saved.ground === "regional" ? "regional" : "enhanced";
      return { ...saved, ground, focalLength, shading2D, intensity2D, enabled: saved.enabled === true };
    }
  } catch { /* Local preferences are optional. */ }
  return TERRAIN_DEFAULTS;
}

export function useTerrain(available, reload) {
  const [settings, setSettings] = useState(initialSettings);
  const osmPreferences = useOsmPreferences(available);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef(null);

  useEffect(() => {
    if (!available) return;
    let token;
    let timer;
    let current;
    async function update(action) {
      clearTimeout(timer);
      current?.abort();
      const controller = current = new AbortController();
      const { signal } = controller;
      let interval = 15000;
      try {
        setBusy(Boolean(action));
        const response = await fetch(endpoint + (action ? "/" + action : ""), {
          signal, ...(action && { method: "POST", headers: { "X-Map-Import-Token": token } }),
        });
        if (response.status === 404) throw new Error("Reopen the viewer from its launcher to enable terrain.");
        const data = await response.json();
        if (signal.aborted) return;
        if (!response.ok) throw new Error(data.error || "Cannot check local terrain.");
        token = data.token;
        if (["running", "pausing"].includes(data.state)) interval = 1200;
        for (const kind of ["dem", "osm"]) {
          if (data[kind]) data[kind].tiles = data[kind].tiles.map(path => location.origin + path);
        }
        setStatus(previous => {
          // Keep the map sources stable while the job's progress changes.
          for (const kind of ["dem", "osm"]) {
            if (data[kind] && previous?.[kind]?.revision === data[kind].revision) data[kind] = previous[kind];
          }
          return data;
        });
        setError("");
      } catch (reason) {
        if (!signal.aborted) setError(reason.message);
      } finally {
        if (!signal.aborted) {
          setBusy(false);
          timer = setTimeout(update, interval);
        }
      }
    }
    request.current = update;
    update();
    return () => {
      request.current = null;
      clearTimeout(timer);
      current?.abort();
    };
  }, [available, reload]);

  useEffect(() => {
    if (status && !status.dem && settings.enabled) setSettings(previous => ({ ...previous, enabled: false }));
  }, [status, settings.enabled]);

  function change(options) {
    const next = { ...settings, ...options };
    setSettings(next);
    try { localStorage.setItem(preferences, JSON.stringify(next)); } catch { /* Session only. */ }
  }

  return { settings, status, busy, error, change, osmPreferences, action: action => request.current?.(action) };
}
