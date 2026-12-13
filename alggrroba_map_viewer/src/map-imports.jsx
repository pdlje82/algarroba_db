import React, { createContext, useEffect, useRef, useState } from "react";
import { otherBuild } from "./ndvi-workflow.js";

export const MapImports = createContext(null);

const endpoints = {
  gapFill: "/gap-fill",
  wildfires: "/wildfires",
  extraNdvi: "/extra-ndvi",
};

async function requestImport(area, options, suffix = "") {
  const response = await fetch("/api/import/" + area + suffix, options).catch((error) => {
    if (error.name === "AbortError") throw error;
    throw new Error("Check that the map viewer's command window is open. The panel will reconnect automatically.");
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) throw new Error(payload?.error || "The map viewer could not return the import status.");
  return payload;
}

export function MapImportProvider({ area, loadMaps, children }) {
  const [status, setStatus] = useState(null);
  const [pendingJob, setPendingJob] = useState(null);
  const [requestedProducts, setRequestedProducts] = useState([]);
  const [connectionError, setConnectionError] = useState("");
  const [errors, setErrors] = useState({});
  const [selection, setSelection] = useState(null);
  const [target, setTarget] = useState(null);
  const saves = useRef(Promise.resolve());
  const starting = useRef(false);
  const polling = useRef(null);

  useEffect(() => {
    if (!area || pendingJob) return;
    const controller = new AbortController();
    polling.current = controller;
    let timer;
    async function poll() {
      try {
        const next = await requestImport(area, { signal: controller.signal });
        if (!controller.signal.aborted) {
          setStatus(next);
          setConnectionError("");
        }
      } catch (error) {
        if (!controller.signal.aborted) setConnectionError(error.message);
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 3500);
    }
    poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [area, pendingJob]);

  const chosen = selection ?? status?.preferredProducts ?? [];

  function selectionRequest(products) {
    return { method: "POST", headers: { "X-Map-Import-Token": status.token, "Content-Type": "application/json" },
      body: JSON.stringify({ products }) };
  }

  function updateProduct(id) {
    const updated = chosen.includes(id) ? chosen.filter((key) => key !== id) : [...chosen, id];
    setSelection(updated);
    setErrors((previous) => ({ ...previous, selected: null }));
    saves.current = saves.current.then(() => requestImport(area, selectionRequest(updated), "/selection"))
      .catch((error) => setErrors((previous) => ({ ...previous, selected: error.message })));
  }

  // Starting a job from a layer uses the same worker as the import panel.
  // The explicit product list applies just once and never edits the saved batch.
  async function startJob(job, products = chosen) {
    if (starting.current || connectionError || !status?.token || otherBuild(job, status.ndviSeries, pendingJob)) return;
    starting.current = true;
    polling.current?.abort();
    setPendingJob(job);
    setErrors((previous) => ({ ...previous, [job]: null }));
    try {
      if (job === "selected") {
        setRequestedProducts(products);
        await saves.current;
        setStatus(await requestImport(area, selectionRequest(products)));
      } else {
        const isSeries = Boolean(status.ndviSeries?.[job]);
        const path = isSeries ? "/ndvi-series/" + job : endpoints[job];
        if (!path) throw new Error("This import is unavailable for the selected area.");
        const result = await requestImport(area, {
          method: "POST", headers: { "X-Map-Import-Token": status.token },
        }, path);
        setStatus((previous) => isSeries
          ? { ...previous, ndviSeries: { ...previous.ndviSeries, [job]: result.ndviSeries } }
          : { ...previous, [job]: result[job] });
      }
    } catch (error) {
      setErrors((previous) => ({ ...previous, [job]: error.message }));
    } finally {
      starting.current = false;
      setPendingJob(null);
    }
  }

  return <MapImports.Provider value={{
    area, status, connectionError, pendingJob, requestedProducts, errors, startJob, chosen, updateProduct, loadMaps,
    target, openStatus: (job, productId) => setTarget({ job, productId }), closeStatus: () => setTarget(null),
  }}>{children}</MapImports.Provider>;
}
