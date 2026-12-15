"""Inspect a single calibrated cell from the monthly or detailed regional mosaic."""

from datetime import date
from functools import lru_cache
from pathlib import Path

from andarax_boundary import inside
from archive import read_manifest, read_record
from eco_pixels import HLS, MONTHLY, _single, _stamp
from ndvi_extras import ARCHIVE as EXTRA
from ndvi_series import archive_name
from regional_detail import FILES
from regional_ndvi import BLOCK, FOLDER
from regional_runtime import REGIONAL_ASSET, decode

VIEWS = ("ndvi", "observed", "difference", "evidence", "hls", "sentinel")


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


@lru_cache(maxsize=12)
def _dates(path, stamp, layer):
    manifest = read_manifest(path)
    rows = {}
    for entry in manifest["layers"]:
        if entry["id"] != layer and path.name != EXTRA:
            continue
        for frame in entry.get("frames", []):
            if frame.get("values") and frame.get("captured"):
                day = frame["captured"]
                rows[day[:7] if layer == MONTHLY else day] = (
                    frame["values"]["path"], day, frame.get("interval"), frame.get("sourceDates", []))
    return manifest["boundary"], manifest.get("regionalKey"), rows


def _archives(root, town, layer):
    if layer == MONTHLY:
        name = archive_name("monthly")
        yield root / name, None
    elif layer == HLS:
        name = FILES["hls"]
        yield root / name, None
    else:
        name = FILES["sentinel-2"]
        yield root / "andarax.sqlite", None
        yield root / EXTRA, None
    folder = root / FOLDER / town
    for key, revision in read_record(folder / "blocks.json").get("blocks", {}).items():
        if not BLOCK.fullmatch(key):
            raise ValueError("Invalid municipal grid.")
        yield folder / key / name, revision


def block(root, body, read_cell=None):
    """Match the displayed date to a published observation, never to a nearby month."""
    root = Path(root).resolve()
    asset = body.get("asset")
    match = REGIONAL_ASSET.fullmatch(asset) if isinstance(asset, str) else None
    lon, lat = point = body.get("lon"), body.get("lat")
    if (not match or match[2] not in VIEWS or not all(type(v) in (float, int) for v in point)
            or not -5 < lon < -1 or not 35 < lat < 39):
        raise ValueError("Choose a regional NDVI frame and a point in the study area.")
    key, view, day = match.groups()
    date.fromisoformat(day)
    layer = {"hls": HLS, "sentinel": "ndvi"}.get(view, MONTHLY)
    mode = view if layer == MONTHLY else "ndvi"
    missing = {"available": False, "asset": asset, "mode": mode}
    path = root / "regional/municipalities.geojson"
    town = _town(path, _stamp(path), key, point)
    if not town:
        return missing
    for archive, revision in _archives(root, town, layer):
        if not archive.is_file():
            continue
        boundary, regional_key, rows = _dates(archive, _stamp(archive), layer)
        row = rows.get(day[:7] if layer == MONTHLY else day)
        if not row or regional_key != revision or not contains(boundary, point):
            continue
        relative, captured, interval, dates = row
        raster = (archive.parent / relative).resolve()
        if not raster.is_relative_to(archive.parent / "values") or raster.suffix != ".tif" or not raster.is_file():
            raise ValueError("This numerical NDVI observation is unavailable.")
        # One native cell avoids caching across a municipal seam or an unselected town.
        read = read_cell or _single
        data = read(str(raster), raster.stat().st_mtime_ns, layer, mode, lon, lat, True)
        return {"available": True, **data, "asset": asset, "layer": layer, "captured": captured,
                "sourceDates": dates, "mode": mode, "interval": interval, "lon": lon, "lat": lat}
    return missing
