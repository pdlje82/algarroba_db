"""Lightweight contracts for the local ecology viewer. GIS work runs in QGIS Python."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from threading import Lock, Thread

import analysis_progress
from calculated_layers import HISTORY, TREE
from archive import preparation_active, preparation_lock, read_manifest, read_record, write_record, PreparationBusy
from historical_tree_sources import FOLDER as HISTORY_INPUTS, GFCC_YEARS, GLAD_YEARS, GPW_YEARS
from import_products import GROUP_VEGETATION
from tree_cover_catalog import TREE_IDS, additional_canopy

LIMIT = 50_000_000_000
DATA = Path("sources/andarax/eco")
REGIONAL_TASKS = {"historyInputs", "regionalRain", "regionalOsm", "landsatRepair", "fireComparisons", "era5Inputs"}
DEFAULTS = TREE.spec["defaults"]
PRODUCTS = {"dynamics": "andarax.eco.sqlite", "rain": "andarax.eco-rain.sqlite",
            "structure": "andarax.eco-structure.sqlite", "trees": "andarax.eco-trees.sqlite",
            "history": "andarax.eco-history.sqlite"}
NAMES = {"dynamics": "Regional vegetation and fire trends", "rain": "PTI-grid rainfall",
         "structure": "Canopy and pilot vegetation height", "trees": "Tree evidence and sample review",
         "history": "Historical tree evidence · 30 m"}
LAYERS = {
    "dynamics": "annual summer winter amplitude contrast median stability trend quality sensitivity controls recovery",
    "rain": ("rain rain-anomaly rain-annual rain-hydro rain-winter rain-spring rain-summer "
             "rain-autumn rain-custom rain-trend rain-confidence rain-difference"),
    "structure": "height canopy orchards", "trees": "score support hatch discrepancy",
    "history": "history-score history-support"
}
LAYER_DB = {"eco-" + name: PRODUCTS[job] for job, names in LAYERS.items() for name in names.split()}
PILOTS = ("alhama-2014-03-25", "terque-2019-07-13")
LABELS = ("tree", "orchard", "shrub", "herb", "bare", "mixed", "uncertain")
_LOCK = Lock()
_RUNS = {}
_CANOPY_RUNS = {}
_INSPECTION = Lock()
_SURFACE = Lock()


def product(root, key):
    path = root / PRODUCTS[key]
    return read_manifest(path) if path.is_file() else {}


def asset_archive(key):
    if key.startswith("eco-wide"):
        return PRODUCTS["trees"]
    return next((db for layer, db in LAYER_DB.items() if key == layer or key.startswith(layer + "-")), None)


def tree_region(root):
    """Report source progress without importing GDAL or starting any downloads."""
    from regional_survey_status import status as first_survey
    shared = root / "regional/structure/shared"
    if not (root / "regional/municipalities.geojson").is_file() or not shared.is_dir():
        return {}
    canopy = read_record(shared / "canopy/status.json")
    if canopy.get("state") in ("running", "retrying") and not preparation_active(shared / "canopy/source-canopy"):
        canopy.update(state="paused", detail="Canopy transfer paused. Resume to reuse the saved strips.")
    if root in _CANOPY_RUNS and canopy.get("state") in ("paused", "failed"):
        canopy.update(state="running", detail="Resuming the canopy transfer.")
    tiles = {path.name for parent in (root, shared)
             for path in (parent / "sources/andarax/eco-structure/chm2020").glob("[0-9]*-[0-9]*.tif")}
    return {"heightDownloading": preparation_active(shared / "source-height"),
            "copernicusYears": sorted(additional_canopy(root)),
            "height2014": first_survey(root),
            "heightReady": (shared / "height-2020.tif").is_file(), "heightTiles": len(tiles),
            "canopy": {k: canopy[k] for k in ("state", "year", "done", "total", "years", "detail", "updated")
                       if k in canopy}}


def mainland_tree_revision(root, weights, vegetation_revision=None):
    """Cheap check for published inputs arriving after a 10 m calculation.

    The GIS worker compares the actual per-year files before calculating.
    Never tie this warning to the importer heartbeat or to rainfall.
    """
    from regional_dynamics import signature, read_status
    from regional_fire_data import regional_fire_status
    from regional_survey_status import MOSAIC
    shared = root / "regional/structure/shared"
    paths = [root / "regional/municipalities.geojson", root / MOSAIC, shared / "height-2020.tif"]
    paths.extend(sorted((shared / "canopy").glob("20[0-9][0-9]")))
    for pair in additional_canopy(root).values():
        paths.extend(pair)
    stamps = {}
    for path in paths:
        try:
            info = path.stat()
            stamps[path.relative_to(root).as_posix()] = (info.st_mtime_ns, info.st_size)
        except FileNotFoundError:
            continue
    if any(weights.get(key) for key in ("summer", "amplitude", "stability")):
        stamps["vegetation"] = (read_status(root).get("revision") if vegetation_revision is None
                                else vegetation_revision)
    if weights.get("stability"):
        stamps["wildfires"] = regional_fire_status(root).get("revision")
    return signature(stamps)


def history_sources(root):
    """Report downloads separately from local map builds. Never return file paths or URLs."""
    folder = root / HISTORY_INPUTS
    result = {}
    csic = read_record(folder / "csic.json")
    if csic:
        if csic.get("state") in ("running", "retrying") and not preparation_active(folder / "csic"):
            csic.update(state="paused", detail="CSIC transfer paused. Saved maps remain available.")
        if "://" in csic.get("detail", ""):
            csic["detail"] = "Could not read the CSIC forest maps. Check the connection and retry."
        result["csic"] = {k: csic[k] for k in ("state", "done", "total", "detail") if k in csic}
    if not folder.is_dir():
        return result
    files = {path.name for path in folder.iterdir()}
    for key, lock, years, note in (
            ("glad", "source-glad", GLAD_YEARS, "Annual modelled canopy height across Europe."),
            ("gfcc", "source-gfcc", GFCC_YEARS, "NASA tree cover references for 2010 and 2015."),
            ("gpw", "gpw", GPW_YEARS, "Global Pasture Watch models median vegetation height, including shrubs.")):
        count = sum(f"{key}-{y}.tif" in files for y in years)
        if not count and lock + ".lock" not in files:
            continue
        state = "complete" if count == len(years) else "running" if preparation_active(folder / lock) else "paused"
        result[key] = dict(state=state, done=count, total=len(years), detail=note)
    periods = sorted(f[5:9] for f in files if f.startswith("clms-") and f.endswith(".tif")
                     and len(f) == 13 and f[5:9].isdigit())
    if periods:
        result["clms"] = dict(state="saved", detail="Copernicus Tree Cover Density · " + ", ".join(periods))
    return result


def _tree_layers(manifest, record):
    """Replace matching dates only in the display catalogue. Keep original analysis grids intact."""
    by_id = {layer["id"]: layer for layer in manifest["layers"]}
    for entry in record["regionalTree"]["layers"]:
        item = by_id.get(entry["id"])
        if item is None:
            manifest["layers"].append(entry)
            continue
        dates = {frame["captured"][:4]: frame for frame in item["frames"]}
        dates.update({frame["captured"][:4]: frame for frame in entry["frames"]})
        item.update(frames=[dates[y] for y in sorted(dates)], regionalTree=True, note=entry["note"])
        if entry["id"] == "eco-canopy":
            item.update(source=entry["source"], sourceUrl=entry["sourceUrl"])


def attach(root, manifest):
    from historical_tree import available_years

    revisions = {}
    eco = {"fires": {}, "weights": DEFAULTS, "requireAll": False, "treeRegional": False, "pilots": list(PILOTS)}
    eco["history"] = dict(weights=HISTORY.spec["defaults"], requireAll=False, years=available_years(root))
    # Previewable 10 m inputs can predate their first score calculation.
    # Keep both the published timeline and the separate 30 m years unchanged.
    eco["treeYears"] = sorted(additional_canopy(root)) if (root / "regional/structure/shared").is_dir() else []
    for job in PRODUCTS:
        record = product(root, job)
        if not record or record["boundary"] != manifest["boundary"]:
            continue
        revisions[job] = record["revision"]
        manifest["layers"].extend(record["layers"])
        if job == "dynamics":
            eco["fires"] = record["fires"]
        if job == "trees":
            eco["weights"] = record["weights"]
            eco["requireAll"] = record.get("requireAll", False)
            if record.get("regionalTree", {}).get("layers"):
                _tree_layers(manifest, record)
                eco["treeRegional"] = True
        if job == "history":
            eco["history"].update(weights=record["weights"], requireAll=record.get("requireAll", False))
        if job == "rain":
            eco["rain"] = record.get("rain", {})
    if "history" not in revisions:
        manifest.setdefault("layerCatalog", []).append(
            dict(id="eco-history-score", title=NAMES["history"], group=GROUP_VEGETATION))
    report = read_record(root / DATA / "summaries.json")
    if revisions.get("dynamics") == report.get("revisions", {}).get("dynamics"):
        for fire_id, values in report.get("fires", {}).items():
            entry = eco["fires"].get(fire_id)
            if entry:
                for row in entry["series"]:
                    for field, value in values.get(row["date"][:7], {}).items():
                        key = "rain" if field == "rain" else "structure"
                        if key in revisions and revisions[key] == report["revisions"].get(key):
                            row[field] = value
    manifest["eco"] = {**eco, "revisions": revisions}
    return "-".join(revisions.values())


def usage(root):
    folders = [root / DATA, root / "sources/weather/andarax/pti", root / "sources/andarax/eco-structure"]
    folders.append(root / "regional/structure/shared")
    folders.append(root / HISTORY_INPUTS)
    folders.extend(root / "values" / Path(name).stem for name in PRODUCTS.values())
    paths = [p for p in root.glob("andarax.eco*") if p.is_file()]
    for folder in folders:
        if folder.is_dir():
            paths.extend(p for p in folder.rglob("*") if p.is_file())
    total = 0
    for path in set(paths):
        try:
            total += path.stat().st_size
        except FileNotFoundError:
            # Downloads and analysis builds atomically replace temporary files.
            continue
    return total


def weights(payload, defaults=DEFAULTS):
    values = payload.get("weights", defaults)
    if (not isinstance(values, dict) or set(values) != set(defaults)
            or any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 100 for v in values.values())
            or not sum(values.values())):
        raise ValueError("Choose at least one indicator and use weights between 0 and 100.")
    if not (values["canopy"] or values["height"]):
        raise ValueError("Select canopy cover or vegetation height for tree evidence.")
    return values


def geometry(shape):
    if not isinstance(shape, dict) or shape.get("type") not in ("Point", "Polygon", "MultiPolygon"):
        raise ValueError("Choose a point or polygon in the study area.")
    def validate(points, depth):
        if not isinstance(points, list) or not points:
            raise ValueError("Missing or invalid map coordinates.")
        if depth:
            for part in points:
                validate(part, depth - 1)
        elif (len(points) != 2 or any(type(n) not in (float, int) or not math.isfinite(n) for n in points)
              or not -4 < points[0] < -1 or not 36 < points[1] < 38):
            raise ValueError("Use longitude and latitude near the Andarax study area.")
    validate(shape.get("coordinates"), {"Point": 0, "Polygon": 2, "MultiPolygon": 3}[shape["type"]])
    return {"type": shape["type"], "coordinates": shape["coordinates"]}


def selection(root, payload):
    jobs = payload.get("jobs")
    if (isinstance(jobs, list) and len(jobs) == 1 and isinstance(jobs[0], str)
            and jobs[0] in REGIONAL_TASKS | {"height2014"} and set(payload) == {"jobs"}):
        # A standalone acquisition. Never accept a client-supplied extent or
        # silently apply model changes while retrieving a survey.
        return {"jobs": jobs}
    if not isinstance(jobs, list) or not jobs or any(not isinstance(j, str) or j not in PRODUCTS for j in jobs):
        raise ValueError("Select one or more analysis products.")
    selected = set(jobs)
    defaults = DEFAULTS
    if "history" in selected:
        if len(selected) != 1 or payload.get("area") is not None:
            raise ValueError("Prepare historical tree evidence separately for the approved mainland.")
        defaults = HISTORY.spec["defaults"]
    if "trees" in jobs:
        selected.update(job for job in ("dynamics", "structure") if not (root / PRODUCTS[job]).is_file())
    area = payload.get("area")
    if area is not None:
        if not isinstance(area, dict) or area.get("type") != "Feature":
            raise ValueError("Select an existing study area.")
        region = geometry(area.get("geometry"))
        if region["type"] == "Point":
            raise ValueError("Choose an area with a mapped perimeter.")
        area = {"type": "Feature", "geometry": region, "properties": {}, "id": str(area.get("id", ""))[:100]}
    result = {"jobs": [j for j in PRODUCTS if j in selected], "weights": weights(payload, defaults), "area": area}
    if "includeCopernicus" in payload:
        if selected != {"history"} or not isinstance(payload["includeCopernicus"], bool):
            raise ValueError("Select Copernicus only for the historical tree product.")
        result["includeCopernicus"] = payload["includeCopernicus"]
    if "requireAll" in payload:
        if not isinstance(payload["requireAll"], bool) or not selected.intersection({"trees", "history"}):
            raise ValueError("Choose whether tree evidence requires every selected input.")
        result["requireAll"] = payload["requireAll"]
    if "rain" in payload:
        from rain_periods import validate_rain
        if "rain" not in selected:
            raise ValueError("Select rainfall to calculate a seasonal window.")
        result["rain"] = validate_rain(payload["rain"])
    return result


def tree_sources(*records):
    """Index the original study's tree indicators by observation year."""
    return {entry["id"][4:]: {int(frame["captured"][:4]): frame for frame in entry["frames"]}
            for record in records for entry in record["layers"] if entry["id"][4:] in DEFAULTS}


def common_tree_years(sources, weights):
    years = [set(sources.get(key, {})) for key, weight in weights.items() if weight]
    return sorted(set.intersection(*years)) if years else []


NO_COMMON_YEAR = ("No year contains every selected tree indicator. Deselect a missing input "
                  "or allow scores from available inputs.")


def preview(root, payload):
    request = selection(root, payload)
    if request["jobs"] == ["regionalOsm"]:
        from regional_osm import refresh_plan
        return refresh_plan(root)
    if request["jobs"] == ["era5Inputs"]:
        from orbit_weather import preview as weather_plan
        return weather_plan(root)
    if request["jobs"] == ["historyInputs"]:
        from regional_history_refresh import preview as history_plan
        return history_plan(root)
    if request["jobs"] == ["regionalRain"]:
        from regional_jobs import RAIN_STEP, space
        from regional_rain import ARCHIVE
        _, label, transfer, retained, working = RAIN_STEP
        budget = space(root, (retained + working) * 10**6)
        plan = dict(steps=[label, "Reuse saved dates and download only missing areas and days.",
                           "Rebuild totals, trends and seasonal changes with your saved comparison periods."],
                    downloadBytes=transfer * 10**6, retainedBytes=retained * 10**6, workingBytes=working * 10**6,
                    usedBytes=budget["used"], limitBytes=budget["limit"])
        if not (root / "regional/municipalities.geojson").is_file():
            plan["blocked"] = "Prepare the approved municipal boundaries in Regional data first."
        elif preparation_active(root / ARCHIVE):
            plan["blocked"] = "A municipal rainfall update is already running."
        elif budget["blocked"]:
            plan["blocked"] = budget["blocked"]
        return plan
    if request["jobs"] == ["landsatRepair"]:
        from regional_landsat_repair import preview as repair_plan
        return repair_plan(root)
    if request["jobs"] == ["fireComparisons"]:
        from regional_fire_batch import preview as fire_plan
        return fire_plan(root)
    used = usage(root)
    if request["jobs"] == ["height2014"]:
        from regional_survey_status import status as first_survey
        survey = first_survey(root)
        network = survey["estimatedBytes"]
        working = 1_000_000_000
        retained = network + (0 if survey["ready"] else 450_000_000)
        plan = dict(steps=[
            f"IGN first vegetation height survey · {survey['done']} of {survey['total']} source tiles saved.",
            "Check saved tiles and download missing ones for the mainland flight area (Dec 2014 – Jan 2015).",
            "Keep positive returns only. Recalculate both tree models after the survey finishes."],
            downloadBytes=network, workingBytes=working, retainedBytes=retained, usedBytes=used,
            limitBytes=LIMIT, treeRegional=True, treeSources={"height2014": survey})
        if not (root / "andarax.sqlite").is_file() or not (root / "regional/municipalities.geojson").is_file():
            plan["blocked"] = "Prepare the Andarax study and approved municipal boundaries first."
        elif used + retained > LIMIT or shutil.disk_usage(root).free < working + retained + 2_000_000_000:
            plan["blocked"] = "Free space for the IGN survey and its temporary files within the 50 GB analysis allowance."
        return plan
    # Conservative allowances including replacement copies, in decimal MB.
    costs = {"dynamics": (0, 2200, 1200), "rain": (60, 200, 150),
             "structure": (17000, 24000, 15000), "trees": (0, 2300, 1800),
             "history": (0, 1500, 1200)}
    regional = tree_region(root) if "trees" in request["jobs"] else {}
    if regional:
        costs["trees"] = (0, 3600, 5500 + 900 * len(regional["copernicusYears"]))
    if request.get("includeCopernicus"):
        costs["history"] = (300, 1800, 1800)
    if "rain" in request:
        costs["rain"] = (0, 100, 20)
    steps, download, working, retained = [], 0, 0, 0
    for job in request["jobs"]:
        network, peak, storage = costs[job]
        saved = (root / PRODUCTS[job]).is_file()
        steps.append(NAMES[job] + (" · reuse local inputs, refresh changed outputs" if saved else " · prepare")
                     + (" · local only" if not network else " · check missing source tiles"))
        download += network
        working = max(working, peak)
        retained += storage
    plan = dict(steps=steps, downloadBytes=download*10**6, workingBytes=working*10**6,
                retainedBytes=retained*10**6, usedBytes=used, limitBytes=LIMIT)
    plan["treeRegional"] = bool(regional)
    if regional:
        plan["treeSources"] = regional
        steps.append("Extend tree maps to the approved mainland with saved canopy, height and greenness.")
        if regional["copernicusYears"]:
            dates = ", ".join(map(str, regional["copernicusYears"]))
            steps.append(f"Saved Copernicus canopy for {dates}. Later scores can differ because the survey method changed.")
        if regional["heightDownloading"] or regional["canopy"].get("state") in ("running", "retrying"):
            steps.append("Tree sources are downloading. Recalculate after downloads finish to include later arrivals.")
    if not (root / "andarax.sqlite").exists():
        plan["blocked"] = "Prepare the Andarax study area first."
    elif "dynamics" in request["jobs"] and not (root / "andarax.ndvi-monthly-fused.sqlite").exists():
        plan["blocked"] = "Prepare Monthly NDVI first."
    elif "rain" in request and not (root / PRODUCTS["rain"]).exists():
        plan["blocked"] = "Prepare the monthly rainfall history first."
    elif used + plan["retainedBytes"] > LIMIT:
        plan["blocked"] = "This selection could exceed the 50 GB analysis allowance. Choose fewer products."
    elif shutil.disk_usage(root).free < (working + retained)*10**6 + 2*10**9:
        plan["blocked"] = "Free space for the new maps and temporary processing files."
    elif "history" in request["jobs"]:
        from historical_tree import available_years
        strict = request.get("requireAll", False)
        plan["treeRegional"] = True
        steps.append("Combine saved structural observations and greenness on the 30 m mainland grid. "
                     "The 10 m model and its review samples stay unchanged.")
        if not (root / "regional/municipalities.geojson").is_file():
            plan["blocked"] = "Prepare the approved municipal boundaries first."
        else:
            plan["treeYears"] = available_years(root, weights=request["weights"], require_all=strict)
            if request.get("includeCopernicus"):
                from archive import profile_directory
                path = profile_directory().parent / "copernicus-token.txt"
                plan["steps"].append("Download Copernicus tree cover from 2018 onward for the mainland. "
                                     "Reuse saved tiles, then check available years again.")
                if not os.environ.get("CDSE_ACCESS_TOKEN") and not (path.is_file() and path.stat().st_size):
                    plan["blocked"] = f"Save a Copernicus Data Space access token in {path} and retry. NASA credentials are separate."
            elif not plan["treeYears"]:
                plan["blocked"] = (NO_COMMON_YEAR if strict else
                                   "No saved historical years have the selected tree cover or height data.")
    elif request.get("requireAll") and not {"dynamics", "structure"}.intersection(request["jobs"]):
        # A requested source rebuild can change the set of available years.
        sources = tree_sources(product(root, "dynamics"), product(root, "structure"))
        if regional:
            # Newly downloaded structure can supply a year omitted from the original study.
            shared = root / "regional/structure/shared"
            for year in TREE_IDS:
                if any((shared / "canopy" / str(year)).glob("*.tif")):
                    sources.setdefault("canopy", {})[year] = {}
            for year in regional["copernicusYears"]:
                sources.setdefault("canopy", {})[year] = {}
            if regional["heightReady"] or regional["heightTiles"]:
                sources.setdefault("height", {})[2020] = {}
            if regional["height2014"]["ready"]:
                sources.setdefault("height", {})[2014] = {}
        plan["treeYears"] = common_tree_years(sources, request["weights"])
        if not plan["treeYears"]:
            plan["blocked"] = NO_COMMON_YEAR
    return plan


def status(root):
    from historical_tree import available_years, revision
    from regional_fire_batch import inventory as fire_inventory
    from tree_vegetation import update_message

    info = read_record(root / DATA / "status.json")
    if info.get("state") == "running" and not active(root):
        info.update(state="failed", detail="Preparation was interrupted. Retry to reuse finished work.")
    sources = []
    records = {key: product(root, key) for key in PRODUCTS}
    revisions = {k: record.get("revision") for k, record in records.items()}
    for key, item in records.items():
        detail = ", ".join(f"{len(l['frames'])} {l['title']}" for l in item.get("layers", []))
        state = "ready" if item else "missing"
        if key == "trees" and item and any(revisions[k] != v for k, v in item.get("inputs", {}).items()):
            state, detail = "outdated", "Source maps have changed. Rebuild tree evidence."
        if key == "trees" and item.get("regionalTree") and state == "ready":
            saved = item["regionalTree"].get("checkedSources")
            weights = item.get("weights", DEFAULTS)
            check = item["regionalTree"].get("vegetationCheck", {})
            # Keep the original vegetation revision fixed when checking structural
            # sources. Compare newly published vegetation only for matching years.
            if not saved or saved != mainland_tree_revision(root, weights, check.get("revision")):
                state = "outdated"
                detail = ("Regional inputs changed. " if saved else "Regional inputs need a check. ") + (
                    "Recalculate to include matching years. Unchanged maps are reused.")
            elif message := update_message(root, check, weights):
                state, detail = "outdated", message
        if key == "trees" and item and "2014" not in item.get("regionalTree", {}).get("years", {}):
            from regional_survey_status import status as first_survey
            if first_survey(root)["ready"]:
                state, detail = "outdated", "Mainland 2014–15 heights are available. Recalculate tree evidence."
        if key == "history" and item:
            check = item.get("vegetationCheck", {})
            if item.get("sourceRevision") != revision(root, check.get("revision")):
                state, detail = "outdated", "Saved inputs changed. Recalculate historical tree evidence to include them."
            elif message := update_message(root, check, item.get("weights", HISTORY.spec["defaults"])):
                state, detail = "outdated", message
        if key == "dynamics" and item:
            monthly = root / "andarax.ndvi-monthly-fused.sqlite"
            if monthly.exists() and item.get("sourceRevision") != read_manifest(monthly)["revision"]:
                state, detail = "outdated", "Monthly maps have changed. Update dynamics."
        sources.append(dict(id=key, name=NAMES[key], state=state,
                            detail=detail or "Prepare this product to see it on the map."))
    regional = tree_region(root)
    if regional:
        score = next(s for s in sources if s["id"] == "trees")
        if score["state"] == "outdated":
            regional["scoreUpdate"] = score["detail"]
    return {"state": "idle", "done": 0, "total": 0, **info, "usedBytes": usage(root), "limitBytes": LIMIT,
            "sources": sources, "treeSources": regional, "fireBatch": fire_inventory(root)[0],
            "regionalRain": (root / "regional/municipalities.geojson").is_file(),
            "historyInputs": (root / "regional/municipalities.geojson").is_file(),
            "historyYears": available_years(root), "historySources": history_sources(root)}


def samples(root):
    records = read_record(root / DATA / "samples.json").get("samples", [])
    labels = read_record(root / DATA / "labels.json")
    matrix = dict(tp=0, tn=0, fp=0, fn=0)
    reviewed = 0
    for item in records:
        vote = labels.get(item["id"])
        if vote:
            reviewed += 1
            item.update(vote)
            if item["holdout"] and item["label"] not in ("mixed", "uncertain") and item["confidence"] != "low":
                prediction = item["score"] >= 50
                actual = item["label"] in ("tree", "orchard")
                matrix[("t" if actual == prediction else "f") + ("p" if prediction else "n")] += 1
    def ratio(a, b):
        return round(a / b, 4) if b else None
    tp = matrix["tp"]
    return dict(samples=records, metrics=dict(**matrix, reviewed=reviewed,
                accuracy=ratio(tp+matrix["tn"], sum(matrix.values())),
                precision=ratio(tp, tp+matrix["fp"]), recall=ratio(tp, tp+matrix["fn"])))


def sample(root, key):
    found = next((s for s in samples(root)["samples"] if s["id"] == key), None)
    if not found:
        raise ValueError("Unknown verification location.")
    return found


def save_label(root, body):
    point = sample(root, body.get("id"))
    if body.get("label") not in LABELS or body.get("confidence") not in ("high", "medium", "low"):
        raise ValueError("Choose a label and confidence.")
    path = root / DATA / "labels.json"
    with preparation_lock(path):
        labels = read_record(path)
        key = point["id"]
        image = read_record(root / DATA / "photos" / (key + ".json"))
        if (image.get("year") != point["year"] or image.get("source") != "PNOA"
                or not (root / DATA / "photos" / (key + ".jpg")).is_file()):
            raise ValueError("Check a year-matched aerial photograph before labelling.")
        labels[key] = {"label": body["label"], "confidence": body["confidence"], "imageYear": image["year"],
                       "source": "PNOA"}
        write_record(path, labels)
    return samples(root)


def worker(root, mode, body):
    launcher = os.environ.get("QGIS_PYTHON") or next((str(path) for path in
        (Path("C:/Program Files/QGIS_3.40.6/bin/python-qgis-ltr.bat"),
         Path("C:/Program Files/QGIS/bin/python-qgis-ltr.bat")) if path.is_file()), None)
    if not launcher:
        raise ValueError("Set QGIS_PYTHON to the installed QGIS Python launcher.")
    command = [launcher, "-B", "eco_worker.py", mode]
    options = dict(cwd=Path(__file__).parent,
                   env={**os.environ, "MAP_VIEWER_DATA_DIR": str(root), "PYTHONIOENCODING": "utf-8"},
                   input=json.dumps(body).encode(),
                   timeout={"prepare": None, "tree-canopy": None, "regional": None, "regional-history": 900, "terrain-analysis": 900,
                            "rain-events": 600, "inspect": 600, "atmosphere-profile": 900, "fog-timeline": 900}.get(mode, 180),
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if mode in ("fog-prepare", "fog-build", "regional-base", "site-aerial-build", "fog-local-build", "lidar-build"):
        options["timeout"] = None
    if mode in ("fog-build", "atmosphere-profile", "fog-timeline", "fog-local-build", "lidar-build"):
        options["env"].update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        options["creationflags"] |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    if mode == "regional-dynamics":
        options["timeout"] = 6 * 3600
        options["env"].update(GDAL_CACHEMAX="128", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        options["creationflags"] |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    try:
        if mode in analysis_progress.WORKERS and analysis_progress.active():
            output = analysis_progress.run_worker(command, **options)
        else:
            output = subprocess.run(command, capture_output=True, **options).stdout
    except subprocess.TimeoutExpired as error:
        raise ValueError('The analysis timed out. Retry with a smaller area or check the imagery connection.') from error
    line = next((v for v in reversed(output.splitlines()) if v.startswith(b"ECO_RESULT ")), None)
    if not line:
        raise ValueError("The GIS process stopped. Check local QGIS and available disk space.")
    payload = json.loads(line[len("ECO_RESULT "):])
    if "error" in payload:
        raise ValueError(payload["error"])
    return payload


def photo(root, key):
    point = sample(root, key)
    folder = root / DATA / "photos"
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / (key + ".jpg")
    with preparation_lock(file):
        if not (file.exists() and file.with_suffix(".json").exists()):
            if usage(root) + 10_000_000 > LIMIT:
                raise ValueError("The analysis storage limit has been reached.")
            worker(root, "photo", point)
        return file.read_bytes()


def active(root):
    from archive import preparation_active
    return root in _RUNS or preparation_active(root / DATA / "building")


def start(root, body):
    request = selection(root, body)
    plan = preview(root, request)
    if plan.get("blocked"):
        raise ValueError(plan["blocked"])
    path = root / DATA / "status.json"
    path.parent.mkdir(parents=True, exist_ok=True)

    def launch():
        try:
            worker(root, "prepare", request)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            write_record(path, {"state": "failed", "jobs": request["jobs"],
                                "stage": "Analysis paused", "detail": str(error)})
        finally:
            with _LOCK:
                _RUNS.pop(root, None)
    with _LOCK:
        if active(root):
            raise PreparationBusy("An analysis is already running.")
        write_record(path, {"state": "running", "jobs": request["jobs"],
                            "stage": "Starting analysis", "detail": plan["steps"][0]})
        _RUNS[root] = Thread(target=launch, daemon=True)
        _RUNS[root].start()
    return status(root)


def resume_canopy(root):
    """Only resume a previously started regional transfer. No arbitrary sources or dates."""
    def run():
        try:
            worker(root, "tree-canopy", {})
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            directory = root / "regional/structure/shared/canopy"
            try:
                with preparation_lock(directory / "source-canopy"):
                    previous = read_record(directory / "status.json")
                    if previous.get("state") != "complete":
                        write_record(directory / "status.json", {**previous, "state": "failed", "detail": str(error)[:200]})
            except PreparationBusy:
                pass  # Another viewer already owns the download.
        finally:
            with _LOCK:
                _CANOPY_RUNS.pop(root, None)

    with _LOCK:
        state = tree_region(root).get("canopy", {}).get("state")
        if root in _CANOPY_RUNS or state not in ("failed", "paused"):
            raise ValueError("Only interrupted canopy downloads can be resumed.")
        _CANOPY_RUNS[root] = Thread(target=run, daemon=True)
        _CANOPY_RUNS[root].start()
    return tree_region(root)


def post(root, action, body):
    if not isinstance(body, dict):
        raise ValueError("Provide an analysis request.")
    if action == "tree-canopy-resume":
        if body:
            raise ValueError("Resume uses the original study boundaries and survey years.")
        return resume_canopy(root)
    if action == "surface":
        with _SURFACE:
            return worker(root, "surface", {})
    if action == "pixels":
        from eco_pixels import block
        return block(root, body)
    if action == "terrain-analysis":
        from terrain_analysis_api import history
        with _INSPECTION:
            return history(root, body)
    if action == "rain-events":
        from rain_event_api import history
        with _INSPECTION:
            return history(root, body)
    if action in ("inspect", "daily-rain"):
        if body.get("whole") is True:
            request = {"geometry": None}
        elif "fireId" in body:
            fire = body["fireId"]
            if not isinstance(fire, str) or fire not in product(root, "dynamics").get("fires", {}):
                raise ValueError("Choose a fire with a prepared history.")
            request = {"geometry": None, "fire_id": fire}
        else:
            request = {"geometry": geometry(body.get("geometry"))}
        if "terrain" in body:
            if not isinstance(body["terrain"], dict):
                raise ValueError("Choose valid terrain settings.")
            request["terrain"] = body["terrain"]
        if body.get("compare") is True:
            request["compare"] = True
        # A regional scan can use most of the GIS worker's memory. Keep the
        # numeric inspector, maps and normal server requests independent.
        with _INSPECTION:
            return worker(root, action, request)
    if action == "label":
        return save_label(root, body)
    return (start if action == "start" else preview)(root, body)
