"""Validate and cache terrain comparisons in the standard-library viewer process."""

from functools import lru_cache
import json
from pathlib import Path
import zlib

from archive import read_record
from eco_api import geometry, worker
from ndvi_series import archive_name
from rain_event_api import _settings
from regional_ndvi import FOLDER
from regional_runtime import active, checked
import regional_rain
import regional_terrain


def _group(item):
    if not isinstance(item, dict) or item.keys() - {"municipalities", "geometry", "terrain"}:
        raise ValueError("Choose a study area and terrain for each group.")
    group = {"municipalities": checked(item.get("municipalities"))}
    if item.get("geometry") is not None:
        group["geometry"] = geometry(item["geometry"])
    if "terrain" in item:
        if not isinstance(item["terrain"], dict):
            raise ValueError("Choose valid terrain settings.")
        # eco_terrain.validate checks the full filter in the GIS process.
        group["terrain"] = item["terrain"]
    return group


def validate(body):
    if not isinstance(body, dict):
        raise ValueError("Choose a terrain comparison.")
    kind = body.get("kind")
    if kind not in ("rain", "daily", "events", "ndvi", "dry"):
        raise ValueError("Choose a supported measurement.")
    allowed = {"kind", "groups", "matchElevation"}
    request = {"kind": kind, "matchElevation": body.get("matchElevation", False)}
    if "bands" in body:
        allowed.add("bands")
        edges = body["bands"]
        if (kind not in ("rain", "dry", "ndvi") or not isinstance(edges, list) or not 2 <= len(edges) <= 42
                or any(type(n) is not int or not 0 <= n <= 4001 for n in edges)
                or any(b <= a for a, b in zip(edges, edges[1:]))):
            raise ValueError("Use ascending, non-overlapping elevation bands from 0 to 4,000 m.")
        request["bands"] = edges
    groups = body.get("groups")
    if not isinstance(groups, list) or not (1 if "bands" in request else 2) <= len(groups) <= 2:
        raise ValueError("Choose two groups to compare or one or two groups for a profile.")
    if type(request["matchElevation"]) is not bool or request["matchElevation"] and len(groups) != 2:
        raise ValueError("Elevation matching requires two groups.")
    request["groups"] = [_group(item) for item in groups]
    if kind == "events":
        allowed.add("settings")
        request["settings"] = _settings(body.get("settings"))
    elif kind == "dry":
        allowed.update(("limit", "hydro"))
        limit, hydro = body.get("limit", 1), body.get("hydro", False)
        if type(limit) not in (int, float) or not 0 < limit <= 100 or type(hydro) is not bool:
            raise ValueError("Choose a dry day threshold and reporting year.")
        request.update(limit=limit, hydro=hydro)
    if body.keys() - allowed:
        raise ValueError("Unexpected terrain comparison options.")
    return request


def _ndvi_versions(root, ids):
    """Include new releases without opening up to 72 unrelated SQLite archives on a probe query."""
    primary = root / archive_name("monthly")
    if not primary.is_file():
        raise ValueError("Prepare monthly NDVI before comparing vegetation.")

    def stamp(path):
        try:
            metadata = path.stat()
        except FileNotFoundError:
            return None
        return metadata.st_mtime_ns, metadata.st_size

    def version(path):
        return path, stamp(path), stamp(path.with_name(path.name + "-wal"))

    yield version(primary)
    for code in ids:
        folder = root / FOLDER / code
        yield stamp(folder / "blocks.json")
        for path in sorted(folder.glob("*/" + primary.name)):
            yield version(path)


def history(root, body):
    """Changes to the NDVI import must never invalidate a cached rainfall comparison."""
    root = Path(root)
    request = validate(body)
    ids = sorted({code for group in request["groups"] for code in group["municipalities"]})
    if set(ids) - set(active(root)):
        raise ValueError("Choose municipalities within the active study area.")
    if not regional_terrain.current(root):
        raise ValueError("Prepare regional terrain before comparing elevations or slopes.")
    surface = read_record(root / regional_terrain.INDEX)
    outline = root / "regional/municipalities.geojson"
    revisions = [surface.get("key"), surface.get("revision"), outline.stat().st_mtime_ns]
    if request["kind"] == "ndvi":
        revisions.extend(_ndvi_versions(root, ids))
    else:
        info = regional_rain.status(root)
        cadence = "monthly" if request["kind"] == "rain" else "daily"
        if cadence not in info["periods"] or set(ids) - set(info["ids"]):
            raise ValueError("Prepare daily and monthly rainfall for the chosen municipalities.")
        revisions.append(info["revision"])
    encoded = json.dumps(request, sort_keys=True, allow_nan=False)
    return json.loads(zlib.decompress(_cached(root, tuple(revisions), encoded)))


@lru_cache(maxsize=12)
def _cached(root, revisions, encoded):
    # A two-sided 100 m profile can span over 60,000 monthly records.
    result = worker(root, "terrain-analysis", json.loads(encoded))
    return zlib.compress(json.dumps(result, separators=(",", ":"), allow_nan=False).encode(), 1)
