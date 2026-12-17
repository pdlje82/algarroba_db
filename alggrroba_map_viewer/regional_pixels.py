"""Inspect a single native cell from a regional satellite or vegetation mosaic."""

from datetime import date
from functools import lru_cache
from pathlib import Path

from andarax_boundary import inside
from archive import read_manifest, read_record
from eco_pixels import HLS, MONTHLY, _single, _stamp
from ndvi_extras import ARCHIVE as EXTRA
from ndvi_series import archive_name
from regional_detail import FILES
from regional_dynamics import FOLDER as DYNAMICS_FOLDER, LAYERS as DYNAMICS_LAYERS
from regional_ndvi import BLOCK, FOLDER, mainland_blocks
from regional_runtime import REGIONAL_ASSET, decode

DYNAMICS = {layer.removeprefix("eco-"): layer for layer in DYNAMICS_LAYERS}
VIEWS = {"ndvi": MONTHLY, "observed": MONTHLY, "difference": MONTHLY, "evidence": MONTHLY,
         "hls": HLS, "sentinel": "ndvi", "ndmi": "ndmi", **DYNAMICS}


def contains(shape, point):
    parts = shape["coordinates"]
    if shape["type"] == "Polygon":
        parts = [parts]
    return any(inside(point, outer) and not any(inside(point, hole) for hole in holes)
               for outer, *holes in parts)


@lru_cache(maxsize=2)
def _towns(path, stamp):
    return {f["properties"]["id"]: f["geometry"] for f in read_record(path)["features"]}


@lru_cache(maxsize=256)
def _town(path, stamp, key, point):
    """A fixed probe keeps its municipality across dates, until the selection or boundary changes."""
    towns = _towns(path, stamp)
    return next((code for code in decode(key) if code in towns and contains(towns[code], point)), None)


@lru_cache(maxsize=48)
def _dates(path, stamp, layer):
    manifest = read_manifest(path)
    rows = {}
    for entry in manifest["layers"]:
        if entry["id"] != layer and path.name != EXTRA:
            continue
        for frame in entry.get("frames", []):
            if frame.get("values") and frame.get("captured"):
                day = frame["captured"]
                # Asset identity is essential for derived layers. New data can
                # replace the same year's result while an older map is open.
                key = day[:7] if layer == MONTHLY else day
                if layer in DYNAMICS_LAYERS:
                    key = frame["asset"]
                rows[key] = (
                    frame["values"]["path"], day, frame.get("interval"), frame.get("sourceDates", []))
                if layer == "ndmi":
                    rows[day, frame["asset"]] = rows[key]
    metadata = {}
    if layer in DYNAMICS_LAYERS:
        metadata["provisional"] = manifest.get("monthlyRelease") is False
        if layer == "eco-trend":
            metadata["eligibleYears"] = manifest.get("years") or sorted({
                int(f["captured"][:4]) for entry in manifest["layers"] if entry["id"] == "eco-annual"
                for f in entry.get("frames", [])
            })
    return manifest["boundary"], manifest.get("regionalKey"), rows, metadata


def _archives(root, town, layer):
    if layer == MONTHLY:
        name = archive_name("monthly")
        yield root / name, None
    elif layer == HLS:
        name = FILES["hls"]
        yield root / name, None
    else:
        name = FILES["ndmi" if layer == "ndmi" else "sentinel-2"]
        yield root / "andarax.sqlite", None
        if layer == "ndvi":
            yield root / EXTRA, None
    folder = root / FOLDER / town
    for key, revision in mainland_blocks(read_record(folder / "blocks.json")).items():
        if not BLOCK.fullmatch(key):
            raise ValueError("Invalid municipal grid.")
        yield folder / key / name, revision


def _vegetation(root, town, body, layer, day):
    """Only sample the exact files contributing to the currently displayed tiles."""
    from regional_runtime import mosaic_entries
    revision = body.get("regionalRevision")
    if (body.get("archive", "andarax") != "andarax" or body.get("layer", layer) != layer
            or body.get("captured", day) != day or not day.endswith("-12-31")):
        raise ValueError("Choose the matching vegetation layer and year.")
    if not isinstance(revision, str) or not revision:
        raise ValueError("Reload the archive to inspect this vegetation map.")
    entries = mosaic_entries(root, revision, body["asset"])
    if not entries:
        raise ValueError("Reload the archive to inspect this vegetation map.")
    folder = root / DYNAMICS_FOLDER / town
    for path, source in entries:
        if path != root / "andarax.eco.sqlite" and not path.is_relative_to(folder):
            continue
        if path.resolve() != path or not path.is_file():
            continue
        boundary, _, rows, metadata = _dates(path, _stamp(path), layer)
        row = rows.get(source)
        # A combined trend can have a shorter time span in one block. The
        # individual source asset still identifies that block's exact result.
        if row and (row[1] == day or (layer == "eco-trend" and row[1] < day)):
            yield path, boundary, row, metadata


def _satellite(root, town, layer, day, body):
    sources = None
    if layer == "ndmi":
        if (body.get("archive", "andarax") != "andarax" or body.get("layer", layer) != layer
                or body.get("captured", day) != day):
            raise ValueError("Choose the matching vegetation moisture layer and date.")
        if "regionalRevision" in body:
            from regional_runtime import mosaic_entries
            revision = body["regionalRevision"]
            entries = mosaic_entries(root, revision, body["asset"]) if isinstance(revision, str) else None
            if not entries:
                raise ValueError("Reload the archive to inspect this vegetation moisture map.")
            # A refresh can replace a crop while the earlier tile remains displayed.
            sources = dict(entries)
    for path, revision in _archives(root, town, layer):
        if (sources is not None and path not in sources) or not path.is_file():
            continue
        boundary, regional_key, rows, metadata = _dates(path, _stamp(path), layer)
        key = day[:7] if layer == MONTHLY else day
        row = rows.get((day, sources[path]) if sources is not None else key)
        if row and regional_key == revision:
            yield path, boundary, row, metadata


def block(root, body, read_cell=None):
    """Match the displayed date to a published observation, never to a nearby month."""
    root = Path(root).resolve()
    asset = body.get("asset")
    match = REGIONAL_ASSET.fullmatch(asset) if isinstance(asset, str) else None
    lon, lat = point = body.get("lon"), body.get("lat")
    if (not match or match[2] not in VIEWS or not all(type(v) in (float, int) for v in point)
            or not -5 < lon < -1 or not 35 < lat < 39):
        raise ValueError("Choose a regional map and a point in the study area.")
    key, view, day = match.groups()
    date.fromisoformat(day)
    layer = VIEWS[view]
    mode = view if layer in (MONTHLY, "ndmi") else "ndvi"
    missing = {"available": False, "asset": asset, "mode": mode}
    path = root / "regional/municipalities.geojson"
    town = _town(path, _stamp(path), key, point)
    if not town:
        return missing
    sources = (_vegetation(root, town, body, layer, day) if view in DYNAMICS
               else _satellite(root, town, layer, day, body))
    for archive, boundary, row, metadata in sources:
        if not contains(boundary, point):
            continue
        relative, captured, interval, dates = row
        raster = (archive.parent / relative).resolve()
        if not raster.is_relative_to(archive.parent / "values") or raster.suffix != ".tif" or not raster.is_file():
            raise ValueError("This numerical map observation is unavailable.")
        # One native cell avoids caching across a municipal seam or an unselected town.
        read = read_cell or _single
        data = read(str(raster), raster.stat().st_mtime_ns, layer, mode, lon, lat, True)
        return {"available": True, **data, **metadata, "asset": asset, "layer": layer, "captured": captured,
                "sourceDates": dates, "mode": mode, "interval": interval, "lon": lon, "lat": lat}
    return missing
