"""Prepare the wildfire catalogue and observed NDVI products for Andarax."""

from datetime import datetime

from archive import read_manifest, read_record, write_record
from landsat_history import andarax_grid, build_history
from satellite_progress import log_message
from wildfire_catalog import ALHAMA, TERQUE, build_catalog
from wildfire_comparisons import build_comparisons
from wildfire_data import CATALOG, PROGRESS


def prepare_wildfires(root, phase):
    base = read_manifest(root / "andarax.sqlite")
    path = root / PROGRESS
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {"state": "running", "phase": phase, "recentLog": []}

    def progress(**fields):
        state.update(fields)
        if "stage" in fields:
            text = fields["stage"]
            if fields.get("detail"):
                text += " · " + fields["detail"]
            if fields.get("total"):
                text += f" · {fields['done']}/{fields['total']}"
            state["recentLog"] = [*state["recentLog"][-11:], {"time": datetime.now().strftime("%H:%M:%S"), "text": text}]
        write_record(path, state)

    progress(stage="Preparing the study grid", done=0, total=0)
    try:
        grid = andarax_grid(base)
        if phase in ("all", "pilots"):
            pilots = build_catalog(root, base, progress, pilots_only=True)
            connections = build_comparisons(root, base, grid, pilots["features"], progress, pilots_only=True)
            for pilot in (TERQUE, ALHAMA):
                if not connections.get(pilot, {}).get("options"):
                    log_message(f"The {pilot} pilot has no supported comparison.")
        if phase in ("all", "catalog"):
            build_catalog(root, base, progress)
        if phase in ("all", "history"):
            build_history(root, base, grid, progress)
        if phase in ("all", "comparisons"):
            saved = read_record(root / CATALOG)
            if saved.get("boundary") != base["boundary"]:
                raise ValueError("Prepare the wildfire catalogue for the approved study area first.")
            build_comparisons(root, base, grid, saved["features"], progress)
        progress(state="complete", stage="Ready", done=state["total"], detail=None)
    except (OSError, RuntimeError, ValueError, ImportError, KeyError) as error:
        progress(state="failed", failure=str(error))
        raise
