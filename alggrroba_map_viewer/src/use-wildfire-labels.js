import { useCallback, useEffect, useRef, useState } from "react";

const endpoint = "/api/archives/andarax/wildfire-labels";

function applyChange(positions, { action, id, mode, dx, dy }) {
  if (!id) return [];
  const others = positions.filter(item => item.id !== id || item.mode !== mode);
  return action === "move" ? [...others, { id, mode, dx, dy }] : others;
}

export function useWildfireLabels(available) {
  const [positions, setPositions] = useState([]);
  const [error, setError] = useState("");
  const request = useRef({ pending: [], busy: false });

  // Apply drops immediately, then write them in order. A delayed response must
  // never undo a newer drag or a reset. Keep failed changes available to retry.
  const sync = useCallback(async () => {
    const state = request.current;
    if (state.busy) return;
    state.busy = true;
    setError("");
    try {
      do {
        const change = state.token && state.pending[0];
        const response = await fetch(endpoint, change ? {
          method: "POST", keepalive: true,
          headers: { "Content-Type": "application/json", "X-Map-Import-Token": state.token },
          body: JSON.stringify(change),
        } : {});
        if (response.status === 404) throw new Error("Restart the viewer to enable saved wildfire labels.");
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Cannot access wildfire label positions.");
        state.token = data.token;
        if (change) state.pending.shift();
        if (!state.pending.length) setPositions(data.positions);
      } while (state.pending.length);
    } catch (reason) {
      state.token = null;
      setError((state.pending.length ? "Wildfire label changes are unsaved. " : "") + reason.message);
    } finally {
      state.busy = false;
    }
  }, []);

  useEffect(() => { if (available) sync(); }, [available, sync]);

  const change = useCallback(update => {
    setPositions(previous => applyChange(previous, update));
    request.current.pending.push(update);
    sync();
  }, [sync]);

  return { positions, change, error, retry: sync };
}
