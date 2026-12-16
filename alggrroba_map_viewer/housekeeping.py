"""Reclaim obsolete *derived* maps after a complete, verified publication.

Source observations, raw-capture databases and display settings are deliberately
outside this allowlist. Call with the preparation lock held.
"""
from pathlib import Path
import json
import re
import shutil
import sqlite3

PRODUCTS = {
    "andarax.ndvi-monthly-fused": "ndvi-monthly-fused",
    "andarax.ndvi-monthly-fused.pilot": "ndvi-monthly-fused",
    "andarax.ndvi-3day-hls": "ndvi-3day-hls",
    "andarax.ndvi-history": "ndvi-history",
    "andarax.wildfire-ndvi": "wildfire-ndvi",
}


def _references(item, assets, files):
    if isinstance(item, dict):
        for key, value in item.items():
            if key == "asset":
                assets.add(value)
            elif key == "path" and isinstance(value, str) and value.endswith(".tif"):
                files.add(value)
            else:
                _references(value, assets, files)
    elif isinstance(item, list):
        for child in item:
            _references(child, assets, files)


def _local_file(root, relative):
    file = root / relative
    if file.resolve() != file or not file.is_relative_to(root) or not file.is_file():
        raise ValueError(f"Missing or redirected analytical file {relative}")
    return file


def obsolete(db, target):
    """Return disposable IDs and rasters. Refuse an incomplete or unfamiliar product."""
    target = Path(target)
    layer = PRODUCTS.get(target.stem)
    if not layer or target.suffix != ".sqlite" or target.resolve() != target:
        raise ValueError("Expected a local derived archive.")
    row = db.execute("SELECT payload FROM manifest WHERE id=1").fetchone()
    manifest = json.loads(row[0]) if row else {}
    layers = manifest.get("layers", [])
    if (manifest.get("base") != layer or len(layers) != 1 or layers[0].get("id") != layer
            or not layers[0].get("frames") or not manifest.get("revision")
            or target.stem == "andarax.ndvi-monthly-fused" and not manifest.get("monthlyRelease")):
        raise ValueError("No complete release is available for housekeeping.")

    for frame in layers[0]["frames"]:
        if not frame.get("asset") or not frame.get("values", {}).get("path", "").endswith(".tif"):
            raise ValueError("An analytical frame is incomplete.")
        if layer == "ndvi-monthly-fused":
            views = frame.get("monthlyViews", {})
            if not all(views.get(name, {}).get("asset") for name in ("difference", "observed", "evidence")):
                raise ValueError("The monthly views are incomplete.")

    # Secondary views (evidence, seasonal difference and observed only) and
    # restart checkpoints also own assets, even when no main frame uses them.
    live, files = set(), set()
    _references(manifest, live, files)
    for result, in db.execute("SELECT result FROM progress"):
        _references(json.loads(result), live, files)
    specs = dict(db.execute("SELECT id, spec FROM assets"))
    visited = set()
    todo = list(live)
    while todo:
        key = todo.pop()
        if key in visited:
            continue
        if key not in specs:
            raise ValueError(f"Missing display asset {key}")
        visited.add(key)
        nested = set()
        _references(json.loads(specs[key]), nested, files)
        todo.extend(nested - visited)
    if not visited or not files:
        raise ValueError("No active analytical maps found.")

    folder = target.parent / "values" / target.stem
    if folder.resolve() != folder:
        raise ValueError("Refusing to clean a redirected values directory.")
    keep = {_local_file(target.parent, name) for name in files}
    if any(file.parent != folder for file in keep):
        raise ValueError("Unexpected shared analytical path.")
    # Only names created by keep_values() in this dedicated product folder.
    kind = r"(?:before|after|change)" if layer == "wildfire-ndvi" else r"(?:\d{4}-\d\d-\d\d|empty)"
    generated = re.compile(re.escape(layer) + "-" + kind + r"(?:-[0-9a-f]{16}){2}\.tif")
    stale_files = {file for file in folder.glob("*.tif")
                   if generated.fullmatch(file.name) and file not in keep and file.resolve() == file}
    return specs.keys() - visited, stale_files


def _old_reports(target, manifest):
    """The monthly pilot and release share the same report directory and preparation lock."""
    from archive import read_manifest
    from ndvi_series import REPORTS, report_name, source_for_layer

    source = source_for_layer(manifest["base"])
    if not source:
        return set()
    directory = target.parent / REPORTS
    name = report_name(source, manifest["revision"])
    if manifest["layers"][0]["ndviSeries"]["report"] != name:
        raise ValueError("Validation report does not match the published revision.")
    current = _local_file(target.parent, Path(REPORTS) / name)
    if not json.loads(current.read_text(encoding="utf-8")):
        raise ValueError("The published report is empty.")
    keep = {name}
    if source == "monthly":
        for stem, layer in PRODUCTS.items():
            sibling = target.with_name(stem + ".sqlite")
            if layer != manifest["base"] or sibling == target:
                continue
            if sibling.with_suffix(".partial").exists():
                return set()
            if sibling.is_file():
                keep.add(read_manifest(sibling)["layers"][0]["ndviSeries"]["report"])
    pattern = re.compile(rf"ndvi-validation-{source}-[0-9a-f]{{16}}\.json")
    return {p for p in directory.glob("*.json") if pattern.fullmatch(p.name)
            and p.name not in keep and p.resolve() == p and p.is_file()}


def _retire_fire_checkpoints(db, manifest):
    # Partial pilot runs must leave full-run recovery points alone.
    entries = manifest.get("comparisons", {}).values()
    if entries and all(c.get("complete") and c.get("checkpoint") for c in entries):
        active = {c["checkpoint"] for c in entries}
        saved = db.execute("SELECT key FROM progress WHERE job='wildfire-comparison'").fetchall()
        db.executemany("DELETE FROM progress WHERE job='wildfire-comparison' AND key=?",
                       ((key,) for key, in saved if key not in active))


def _compact_if_needed(db, target):
    # Small amounts of free space are reused on the next append. A large
    # rewrite needs extra room for both SQLite's temporary copy and WAL.
    unused = db.execute("PRAGMA freelist_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    size = target.stat().st_size
    if unused < 64 * 1024**2 or (unused < size / 10 and unused < 512 * 1024**2):
        return
    if shutil.disk_usage(target.parent).free < size * 2 + 1024**3:
        print("Housekeeping deferred database compaction due to low disk space.", flush=True)
        return
    db.execute("VACUUM")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


def prune_analysis(db, target):
    """Only generated rasters and tiles from the ecology renderers."""
    import eco_api
    from archive import published_layers
    if target.name not in (eco_api.PRODUCTS["rain"], eco_api.PRODUCTS["trees"],
                           eco_api.PRODUCTS["structure"], eco_api.PRODUCTS["history"]):
        return
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            doc = json.loads(db.execute("SELECT payload FROM manifest WHERE id=1").fetchone()[0])
            folder = target.parent / "values" / target.stem
            live, files = set(), set()
            if not doc.get("layers") or db.execute("SELECT 1 FROM progress LIMIT 1").fetchone():
                return
            mainland = doc.get("regionalTree", {}).get("layers", [])
            mainland_ids = {entry["id"] for entry in mainland if entry["frames"]}
            # The mainland canopy and height copies belong to the tree
            # archive even though the original surveys live in structure.
            if mainland and (target.name != eco_api.PRODUCTS["trees"] or
                             any(not item.get("regionalTree") or not item["frames"] for item in mainland)):
                return
            for layer in doc["layers"]:
                if eco_api.LAYER_DB.get(layer["id"]) != target.name:
                    return
                if not layer["frames"] and layer["id"] not in mainland_ids:
                    return
            for layer in published_layers(doc):
                for frame in layer["frames"]:
                    if eco_api.asset_archive(frame["asset"]) != target.name:
                        return
                    live.add(frame["asset"])
                    path = _local_file(target.parent, frame["values"]["path"])
                    if path.parent != folder:
                        return
                    files.add(path)
            known = {key for key, in db.execute("SELECT id FROM assets")}
            if not live <= known:
                return
            retired = [(key,) for key in known - live if eco_api.asset_archive(key) == target.name]
            db.executemany("DELETE FROM tiles WHERE asset=?", retired)
            db.executemany("DELETE FROM assets WHERE id=?", retired)
        for file in folder.glob("eco-*.tif"):
            if (file not in files and file.resolve() == file and eco_api.asset_archive(file.name) == target.name
                    and re.fullmatch(
                        r"(?:eco-[a-z-]+-\d{4}(?:-\d\d-\d\d)?-[a-f0-9]{16}|"
                        r"eco-rain-(?:annual|hydro|winter|spring|summer|autumn|custom|trend|confidence|difference)"
                        r"-[a-f0-9]{20})-[a-f0-9]{16}\.tif", file.name)):
                file.unlink(missing_ok=True)
        _compact_if_needed(db, target)
    except (OSError, sqlite3.Error, TypeError, KeyError, ValueError) as error:
        print(f"Analysis cleanup deferred. {error}", flush=True)


def after_publish(db, target):
    """Prune cache records first so a build can never reuse a removed raster."""
    if target.stem not in PRODUCTS:
        if target.stem in ("andarax.eco-rain", "andarax.eco-trees", "andarax.eco-structure", "andarax.eco-history"):
            prune_analysis(db, target)
        return
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            manifest = json.loads(db.execute("SELECT payload FROM manifest WHERE id=1").fetchone()[0])
            if target.stem == "andarax.wildfire-ndvi":
                _retire_fire_checkpoints(db, manifest)
            ids, files = obsolete(db, target)
            reports = _old_reports(target, manifest)
            keys = [(key,) for key in ids]
            db.executemany("DELETE FROM tiles WHERE asset=?", keys)
            db.executemany("DELETE FROM assets WHERE id=?", keys)
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("A display tile has no asset.")
        # Deliberately after commit. If interrupted, the next successful
        # publication also sweeps leftover versioned files.
        for file in files | reports:
            file.unlink(missing_ok=True)
        if ids or files or reports:
            print(f"Housekeeping removed {len(ids)} obsolete display assets, "
                  f"{len(files)} rasters and {len(reports)} reports.", flush=True)
        _compact_if_needed(db, target)
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, IndexError) as error:
        print(f"Housekeeping deferred for {target.name}. {error}", flush=True)
