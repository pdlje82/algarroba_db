import { useCallback, useEffect, useRef, useState } from "react";
import { osmDefaults } from "./terrain-osm.js";

const endpoint = "/api/terrain/andarax/osm-settings";
const draftKey = "algarroba.andarax.osm.pending";

// Keep a local draft until the archive confirms the write, including when
// the tab closes during a slider drag or the local server needs a restart.
function readDraft() {
  try {
    const draft = JSON.parse(localStorage.getItem(draftKey));
    const keys = Object.keys(osmDefaults);
    if (draft && Object.keys(draft).length === keys.length &&
        keys.every(key => typeof draft[key] === typeof osmDefaults[key]) &&
        Number.isInteger(draft.opacity) && draft.opacity >= 0 && draft.opacity <= 100) return draft;
  } catch { /* The map archive works even when browser storage is disabled. */ }
  return null;
}

export function useOsmPreferences(available) {
  const [draft] = useState(readDraft);
  const [settings, setSettings] = useState(draft ?? osmDefaults);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const request = useRef({ pending: draft, busy: false });

  // One write at a time. While it runs, coalesce rapid slider edits into
  // the latest complete selection. Never apply an older response over an edit.
  const sync = useCallback(async () => {
    const state = request.current;
    if (state.busy) return;
    state.busy = true;
    setError("");
    try {
      do {
        const change = state.token && state.pending;
        const response = await fetch(endpoint, change ? {
          method: "POST", keepalive: true,
          headers: { "Content-Type": "application/json", "X-Map-Import-Token": state.token },
          body: JSON.stringify(change),
        } : {});
        if (response.status === 404) throw new Error("Restart the viewer to save these choices in your map folder.");
        const data = await response.json();
        if (!response.ok || !data.token) throw new Error(data.error || "Cannot access OpenStreetMap preferences.");
        state.token = data.token;
        if (change && state.pending === change) {
          state.pending = null;
          try {
            if (localStorage.getItem(draftKey) === JSON.stringify(change)) localStorage.removeItem(draftKey);
          } catch { /* Browser storage is optional. */ }
        }
        if (!state.pending) setSettings(data.settings ?? osmDefaults);
      } while (state.pending);
    } catch (reason) {
      state.token = null;
      setError(reason.message);
    } finally {
      state.busy = false;
      setSaving(false);
    }
  }, []);

  useEffect(() => { if (available) sync(); }, [available, sync]);

  function change(options) {
    const state = request.current;
    const next = { ...(state.pending ?? settings), ...options };
    state.pending = next;
    setSettings(next);
    setSaving(true);
    try { localStorage.setItem(draftKey, JSON.stringify(next)); } catch { /* Archive save still runs. */ }
    sync();
  }

  return { settings, change, error, saving, retry: sync };
}
