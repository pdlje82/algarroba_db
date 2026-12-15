"""Validate and cache read-only wet spell queries in the viewer process."""

from functools import lru_cache
import json

from eco_api import geometry, product, worker
from rain_periods import validate_months
from regional_rain import status
from regional_runtime import checked


def _settings(value):
    required = {"months", "wet", "minimum", "separation", "heavy"}
    if not isinstance(value, dict) or set(value) != required:
        raise ValueError("Choose rainfall months and event thresholds.")
    validate_months(value["months"])
    for key, low, high in (("wet", .1, 100), ("minimum", 0, 1000), ("heavy", .1, 1000)):
        if type(value[key]) not in (int, float) or not low <= value[key] <= high:
            raise ValueError("Choose valid rainfall thresholds in millimetres.")
    if type(value["separation"]) is not int or not 1 <= value["separation"] <= 31:
        raise ValueError("Separate spells by 1 to 31 dry days.")
    return value


def history(root, body):
    """The same location inputs as daily rainfall, with independent cell-level counting."""
    modes = {"municipalities", "whole", "fireId"}.intersection(body)
    if (len(modes) > 1 or ("geometry" in body and modes - {"municipalities"})
            or set(body) - modes - {"geometry", "terrain", "compare", "settings"}):
        raise ValueError("Choose a single analysis location.")
    request = {"settings": _settings(body.get("settings"))}
    info = status(root)
    if not info["ready"] or "daily" not in info["periods"]:
        raise ValueError("Prepare daily and monthly rainfall in Regional data to analyse rain events.")
    revisions = [info["revision"]]
    if "municipalities" in body:
        ids = checked(body["municipalities"])
        if set(ids) - set(info["ids"]):
            raise ValueError("Prepare rainfall for all selected municipalities.")
        request["municipalities"] = ids
    if "geometry" in body:
        request["geometry"] = geometry(body["geometry"])
    elif "fireId" in body:
        fire = body["fireId"]
        dynamics = product(root, "dynamics")
        if not isinstance(fire, str) or fire not in dynamics.get("fires", {}):
            raise ValueError("Choose a fire with a prepared history.")
        request["fireId"] = fire
        revisions.append(dynamics["revision"])
    elif body.get("whole") is True:
        request["whole"] = True
    elif not modes or "whole" in modes:
        raise ValueError("Choose an analysis location.")
    if "municipalities" not in request:
        base = root / "andarax.sqlite"
        revisions.append(base.stat().st_mtime_ns if base.exists() else None)
    if type(body.get("compare", False)) is not bool:
        raise ValueError("Choose whether to compare north and south.")
    if "terrain" in body:
        if not isinstance(body["terrain"], dict):
            raise ValueError("Choose valid terrain settings.")
        request["terrain"] = body["terrain"]
    if body.get("compare") or "terrain" in body:
        from archive import read_record
        from regional_terrain import INDEX
        request["compare"] = body.get("compare", False)
        terrain = read_record(root / INDEX)
        revisions.extend((terrain.get("key"), terrain.get("revision")))
    return _cached(root, tuple(revisions), json.dumps(request, sort_keys=True))


@lru_cache(maxsize=24)
def _cached(root, revisions, encoded):
    return worker(root, "rain-events", json.loads(encoded))
