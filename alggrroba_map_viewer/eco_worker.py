"""Run analysis in the same isolated QGIS environment as satellite preparation."""
import json
import os
from pathlib import Path
import sys
import time

import analysis_progress
from archive import preparation_lock, read_record, write_record
from eco_api import DATA, LIMIT, PRODUCTS, REGIONAL_TASKS, selection, usage


def prepare(root, request):
    options = selection(root, request)
    directory = root / DATA
    directory.mkdir(parents=True, exist_ok=True)
    status = directory / "status.json"
    last_check = 0

    def progress(**fields):
        nonlocal last_check
        if options["jobs"][0] not in REGIONAL_TASKS and time.monotonic() - last_check > 5:
            last_check = time.monotonic()
            if usage(root) >= LIMIT:
                raise ValueError("Reached the 50 GB analysis allowance. Preparation paused.")
        write_record(status, {"state":"running", "jobs": options["jobs"], **fields})

    with preparation_lock(directory / "building"):
        area = options.get("area")
        for job in options["jobs"]:
            if job in ("fireComparisons", "landsatRepair", "historyInputs", "era5Inputs", "regionalOsm"):
                if job == "regionalOsm":
                    from regional_osm import refresh as run
                elif job == "era5Inputs":
                    from orbit_weather import run
                elif job == "historyInputs":
                    from regional_history_refresh import run
                elif job == "landsatRepair":
                    from regional_landsat_repair import run
                else:
                    from regional_fire_batch import run
                result = run(root, progress)
                write_record(status, result)
                return result
            progress(stage="Preparing " + job, done=0, total=1)
            if job == "regionalRain":
                # The rainfall archive has its own exclusive lock. Do not start
                # another regional publisher or touch its monthly job record.
                from regional_rain_build import build
                info = build(root, progress)
                offline = info.get("offline")
                result = dict(state="partial" if offline else "complete", jobs=[job],
                              stage="Using saved rainfall" if offline else "Municipal rainfall ready",
                              done=1, total=1,
                              detail=f"{len(info['ids'])} municipalities through {info['end']}. " +
                                     ("Could not check the latest release. Retry when connected." if offline else
                                      "Load results to see the updated maps."))
                write_record(status, result)
                return result
            if job == "height2014":
                from regional_tree_survey import download
                report = download(root, progress)
                result = dict(state="complete", jobs=[job], stage="2014–15 mainland survey ready",
                              done=report["total"], total=report["total"],
                              detail=f"Positive heights cover {report['coverage']:.1f}% of the mainland. "
                                     "Recalculate the 10 m and historical 30 m tree maps to use this survey.")
                write_record(status, result)
                return result
            elif job == "dynamics":
                from eco_dynamics import build
                from wildfire_data import CATALOG
                active = {f.get("id") for f in read_record(root / CATALOG).get("features", [])}
                pilots = [area["id"]] if area and area["id"] in active else None
                with preparation_lock(root/"andarax.ndvi-monthly-fused.sqlite"):
                    build(root, progress, pilots=pilots)
            elif job == "rain":
                from eco_rain import build_rain
                with preparation_lock(root/PRODUCTS[job]):
                    build_rain(root, progress, options.get("rain"))
            elif job == "structure":
                from eco_structure import build_structure
                build_structure(root, progress, areas=[area] if area else None)
            elif job in ("trees", "history"):
                if job == "history":
                    from historical_tree import build
                    if options.get("includeCopernicus"):
                        from eco_structure import _download_tcd
                        from historical_tree_epochs import copernicus, _grid
                        _download_tcd(root, {"bounds": _grid(root)[2]}, progress, historical=True)
                        copernicus(root, progress)
                else:
                    from eco_trees import build
                with preparation_lock(root/PRODUCTS[job]):
                    build(root, options["weights"], progress, require_all=options.get("requireAll", False))
        if (root / PRODUCTS["dynamics"]).is_file() and set(options["jobs"]) - {"trees", "history"}:
            from eco_inspect import summarize
            summarize(root, progress)
        result = {"state":"complete", "jobs": options["jobs"], "stage":"Analysis ready", "done":1, "total":1,
                  "detail":"Reload the archive to view the prepared maps."}
        write_record(status, result)
        return result


def execute(root, mode, body):
    if mode == "regional-base":
        from regional_base import execute as mainland
        return mainland(root, body["product"])
    if mode == "site-aerial-build":
        from site_aerial import build
        return build(root, body)
    if mode == "fog-prepare":
        from fog_prepare import prepare as prepare_fog
        return prepare_fog(root)
    if mode in ("lidar-build", "lidar-plan", "lidar-validate"):
        from lidar_worker import build, plan, validate, GridSizeError
        run = {"lidar-build": build, "lidar-plan": plan, "lidar-validate": validate}[mode]
        try:
            return run(root, body)
        except GridSizeError as error:
            # Keep all three size checks. Unexpected worker errors still use
            # the short, redacted diagnostic in the outer exception handler.
            return {"error": str(error)}
    if mode == "fog-local-build":
        from fog_local_worker import build
        return build(root, body)
    if mode == "fog-build":
        from fog_jobs import build
        return build(root, body)
    if mode == "atmosphere-profile":
        from atmosphere_profile import analyze
        return analyze(root, body)
    if mode == "fog-timeline":
        from fog_timeline import analyze
        return analyze(root, body)
    if mode == "fog-ecology" and body.get("region"):
        from fog_ecology import ecology
        return ecology(root, body)
    if mode == "fog-ecology":
        from fog_prepare import ecology
        return ecology(root, body)
    if mode == "regional-dynamics":
        from regional_dynamics import prepare as vegetation
        return vegetation(root, body["ids"])
    if mode == "regional-display":
        from regional_boundaries import display_mesh
        return display_mesh()
    if mode == "regional":
        from regional_jobs import execute as run_regional
        return run_regional(root, body)
    if mode == "regional-history":
        from regional_stats import aggregate
        return aggregate(root, **body)
    if mode == "terrain-analysis":
        from terrain_analysis import analyze
        return analyze(root, body)
    if mode == "regional-rain-shape":
        from regional_rain_build import spatial_history
        return spatial_history(root, **body)
    if mode == "surface":
        from regional_terrain import prepare_surface
        return prepare_surface(root)
    if mode == "daily-rain":
        from eco_daily import daily_history
        return daily_history(root, **body)
    if mode == "rain-events":
        from rain_event_grid import analyze
        return analyze(root, body)
    if mode == "inspect":
        from eco_inspect import inspect
        return inspect(root, **body)
    if mode == "photo":
        from eco_structure import load_sample
        data, year = load_sample(root, body["lon"], body["lat"], body["year"])
        if str(year) != str(body["year"]) or not data.startswith(b"\xff\xd8") or len(data) > 10_000_000:
            raise ValueError("No matching aerial survey is available.")
        path = root / DATA / "photos" / (body["id"] + ".jpg")
        if path.parent != root / DATA / "photos":
            raise ValueError("Unexpected image location.")
        path.with_suffix(".part").write_bytes(data)
        path.with_suffix(".part").replace(path)
        write_record(path.with_suffix(".json"), {"year": int(year), "source": "PNOA"})
        return {"year": int(year)}
    if mode == "tree-canopy":
        from regional_tree_sources import download
        download(root)
        return {"state":"complete"}
    if mode == "prepare":
        return prepare(root, body)
    raise ValueError("Unknown analysis request.")


if __name__ == "__main__":
    try:
        root = Path(os.environ["MAP_VIEWER_DATA_DIR"]).resolve()
        mode = sys.argv[1]
        if mode in analysis_progress.WORKERS and os.environ.get("ECO_READ_PROGRESS") == "1":
            body = analysis_progress.worker_input()
            with analysis_progress.reporting(analysis_progress.worker_message):
                result = execute(root, mode, body)
                analysis_progress.report("Preparing chart data")
        else:
            result = execute(root, mode, json.load(sys.stdin))
        output = json.dumps(result, allow_nan=False)
    except Exception as error:
        import traceback
        traceback.print_exc(file=sys.stderr)
        message = str(error).splitlines()[0][:230] if str(error) else "GIS preparation stopped."
        if "://" in message or "token=" in message.lower():
            message = "A data provider request failed. Check source access and retry."
        output = json.dumps({"error":message})
    print("ECO_RESULT " + output, flush=True)
