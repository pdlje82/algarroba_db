"""Read the regional wildfire catalogue independently of satellite coverage."""
from datetime import date, timedelta
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re

from archive import STUDY_AREA, read_manifest, read_record
from wildfire_data import CATALOG, COMPARISON_WINDOW, DIRECTORY, wildfire_payload


REGIONAL_FIRES = Path("regional/wildfires/catalog.json")
EVENTS = REGIONAL_FIRES.parent / "events"
PAIR = re.compile(r"regional-fire-([0-9a-f]{16})-(before|after|change)-[0-9a-f]{16}")


def event_key(event_id):
    return sha256(event_id.encode()).hexdigest()[:16]


def comparison_archive(asset):
    match = PAIR.fullmatch(asset)
    return EVENTS / match[1] / "pair.sqlite" if match else None


@lru_cache(maxsize=2)
def _load(path, revised):
    # The catalog is atomically replaced. Cache only the immutable regional data,
    # never the chosen municipalities or which analyses are available.
    return read_record(path)


def _catalog(root):
    path = root / REGIONAL_FIRES
    return _load(path, path.stat().st_mtime_ns) if path.is_file() else {}


def satellite_gap(root, event):
    """Recognize only a proven mission mismatch in the saved perimeter catalogues.

    A missing or unreadable catalogue still needs preparation. Newer fires
    can use local Sentinel-2 and original fires can use another catalogue.
    """
    props = event["properties"]
    if not props.get("start") or props["start"] >= "2017-01-01":
        return None
    try:
        start = date.fromisoformat(props["start"])
        end = max(start, date.fromisoformat(props.get("end") or props.get("mapped") or props["start"]))
        width = timedelta(days=COMPARISON_WINDOW)
        first, last = start - width, end + width
        folder = root / EVENTS / event_key(event["id"]) / DIRECTORY / "landsat"
        if not folder.is_dir() or last >= date.today():
            return None
        original = root / CATALOG
        if original.is_file() and any(row["id"] == event["id"] for row in
                                      _load(original, original.stat().st_mtime_ns)["features"]):
            return None
        before, after = set(), set()
        for year in range(first.year, last.year + 1):
            path = folder / f"catalog-{year}-01-01-{year}-12-31.json"
            saved = read_record(path)
            if saved.get("boundary") != event["geometry"]:
                return None
            for scene in saved["items"]:
                day = date.fromisoformat(scene["date"])
                satellite = scene["platform"]
                if day.year != year or satellite not in ("landsat-5", "landsat-7", "landsat-8", "landsat-9"):
                    return None
                if first <= day < start:
                    before.add(satellite)
                elif end < day <= last:
                    after.add(satellite)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None
    if before and after and before.isdisjoint(after):
        def names(sources):
            return ", ".join(name.replace("-", " ").title() for name in sorted(sources))
        return (f"The saved catalogue has {names(before)} before the fire and {names(after)} after it. "
                f"The comparison needs the same satellite on both sides within {COMPARISON_WINDOW} days "
                "to avoid mistaking a sensor difference for a change in greenness.")
    return None


def regional_fire_status(root):
    catalog = _catalog(root)
    return {"available": bool(catalog), "count": len(catalog.get("features", [])),
            "revision": catalog.get("revision")}


def regional_wildfires(root, base):
    local = wildfire_payload(root, base)
    catalog = _catalog(root)
    if not catalog:
        return local
    local_by_id = {event["id"]: event["properties"] for event in local["features"]}
    analysis = root / "andarax.eco.sqlite"
    histories = read_manifest(analysis) if analysis.is_file() else {}
    studies = histories.get("fires", {}) if histories.get("boundary") == base.get("boundary") else {}
    # Historical comparisons refer to the original cropped footprint. They
    # retain their original revision checks and do not represent newly added land.
    availability = {
        event_id: {"areaHa": props["studyAreaHa"], "history": event_id in studies,
                   "detailed": bool(studies.get(event_id, {}).get("pilot")),
                   "comparison": bool(local["comparisons"].get(event_id, {}).get("options"))}
        for event_id, props in local_by_id.items()
    }
    comparisons = dict(local["comparisons"])
    for event in catalog["features"]:
        key = event["id"]
        path = root / EVENTS / event_key(key) / "pair.sqlite"
        if not path.is_file():
            if reason := satellite_gap(root, event):
                availability.setdefault(key, {}).update(comparisonGap=reason)
            continue
        prepared = read_manifest(path)["comparisons"].get(key, {})
        if prepared.get("eventRevision") != event["properties"]["eventRevision"]:
            continue
        # Never overwrite the original choices. Offer both versions explicitly.
        original = comparisons.get(key, {}).get("options", [])
        options = [*prepared["options"], *original]
        comparisons[key] = {**prepared, "options": options}
        availability.setdefault(key, {}).update(comparison=bool(options), regional=bool(prepared["options"]))
    return {**catalog, "comparisons": comparisons, "analysis": availability,
            "selection": read_record(root / STUDY_AREA).get("selection")}
