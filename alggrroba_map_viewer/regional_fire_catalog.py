"""Refresh fire vectors for every approved municipality, independent of NDVI jobs.

Run with QGIS Python: regional_fire_catalog.py <archive folder>
The original Andarax catalogue, comparisons and ecological studies stay intact.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path

from osgeo import ogr

from archive import preparation_lock, read_record, write_record
from geodata import ANALYSIS_CRS, geometry_bounds, transform_geometry
from ndvi_observations import signature
from regional_fire_data import REGIONAL_FIRES
from wildfire_catalog import (ALHAMA, TERQUE, effis_features, feature, from_effis, from_rediam,
                              point_records, polygon, rediam_features, same_event, terque_feature)
from wildfire_data import CATALOG, DIRECTORY


def projected(shape):
    return transform_geometry(ogr.CreateGeometryFromJson(json.dumps(shape)), 4326, ANALYSIS_CRS)


def export(shape):
    return json.loads(transform_geometry(shape, ANALYSIS_CRS, 4326).ExportToJson())


def municipalities(root):
    features = read_record(root / "regional" / "municipalities.geojson").get("features", [])
    chosen = [f for f in features if f["properties"]["proposed"]]
    if not chosen:
        raise ValueError("Prepare the approved municipal boundaries before the fire catalogue.")
    areas = {}
    names = {}
    merged = ogr.Geometry(ogr.wkbMultiPolygon)
    for entry in chosen:
        code = entry["properties"]["id"]
        names[code] = entry["properties"]["name"]
        areas[code] = polygon(projected(entry["geometry"]))
        for part in areas[code]:
            merged.AddGeometry(part)
    study = merged.UnionCascaded()
    footprint = transform_geometry(study, ANALYSIS_CRS, 4326)
    return study, areas, names, {"bounds": list(geometry_bounds(footprint)),
                                 "boundary": json.loads(footprint.ExportToJson())}


def overlaps(event, areas):
    """Measure each municipal share from the original polygon before rounding."""
    shape = projected(event.get("sourceGeometry", event["geometry"]))
    point = event["geometry"]["type"] == "Point"
    if not point:
        shape = polygon(shape)
    matches = [(code, area) for code, area in areas.items() if shape.Intersects(area)]
    if point:
        return [{"id": code, "ha": None} for code, _ in matches]
    parts = []
    for code, area in matches:
        clip = polygon(shape.Intersection(area))
        if clip.IsEmpty():
            continue
        hectares = clip.GetArea() / 10000
        # A multi-municipality fire stays one event. Carry the pieces so a
        # changing selection needs no GIS subprocess or repeat downloads.
        part = {"id": code, "ha": round(hectares, 5)}
        if len(matches) > 1:
            xy = export(max(clip, key=lambda member: member.GetArea()).PointOnSurface())
            part.update(geometry=export(clip), coordinates=xy["coordinates"])
        parts.append(part)
    return sorted(parts, key=lambda item: -item["ha"])


def restore(study, saved):
    p = saved["properties"]
    original = ogr.CreateGeometryFromJson(json.dumps(saved["sourceGeometry"]))
    return feature(study, original, identity=saved["id"], name=p["name"], start=p["start"],
                   end=p.get("end"), mapped=p.get("mapped"), available=p["visibleFrom"],
                   source=p["source"], url=p["sourceUrl"], status=p["status"], precision=p["datePrecision"],
                   provider_area=p.get("providerAreaHa"), related=p.get("relatedSourceUrl"),
                   end_source=p.get("endSourceUrl"), source_id=p.get("sourceRecordId"))


def merge_events(events, previous):
    """Keep the most authoritative perimeter and stable identifiers across refreshes."""
    result = []
    for entry in events:
        if not entry or any(same_event(entry, known) for known in result):
            continue
        p = entry["properties"]
        for old in previous:
            before = old["properties"]
            same_source = (p.get("sourceRecordId") and p["source"] == before["source"]
                           and p["sourceRecordId"] == before.get("sourceRecordId"))
            if same_source or same_event(entry, old):
                if entry["id"] not in (ALHAMA, TERQUE):
                    entry["id"] = p["id"] = old["id"]
                break
        if not any(entry["id"] == known["id"] for known in result):
            result.append(entry)
    return sorted(result, key=lambda event: (event["properties"]["visibleFrom"], event["id"]))


def build(root, *, saved_only=False, progress=None):
    study, areas, names, base = municipalities(root)
    target = root / REGIONAL_FIRES
    inputs = target.parent / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    old = read_record(root / CATALOG).get("features", [])
    restored = [fire for item in old if item.get("sourceGeometry") and (fire := restore(study, item))]
    previous = read_record(target)
    regional = previous.get("features", []) if previous.get("municipalities") == names else []
    years = range(2008, date.today().year + 1)
    states, failures, official = {}, {}, []
    def report(done, detail):
        if progress:
            progress(stage="Checking wildfire perimeters", done=done, total=len(years) + 2, detail=detail)
        else:
            print(detail, flush=True)

    report(0, f"Checking annual sources for {len(names)} municipalities")
    if saved_only:
        def cached(key):
            record = read_record(inputs / (key + ".json"))
            if record.get("boundary") == base["boundary"]:
                return record["items"], "cached"
            return [], "unavailable"
    with ThreadPoolExecutor(max_workers=5) as pool:
        requests = {y: (pool.submit(cached, "rediam-" + str(y)) if saved_only
                        else pool.submit(rediam_features, base, y, inputs, failures)) for y in years}
        effis = pool.submit(cached, "effis") if saved_only else pool.submit(effis_features, base, inputs, failures)
        for year, request in requests.items():
            items, state = request.result()
            states[str(year)] = state
            official.extend(f for item in items if (f := from_rediam(study, item, year)))
            report(len(states), f"REDIAM {year} · {state} · {len(items)} source records")
        results, effis_state = effis.result()
    report(len(years) + 1, f"EFFIS · {effis_state} · {len(results)} source records. Checking overlaps.")
    if not any(state != "unavailable" for state in [*states.values(), effis_state]):
        raise ValueError("No regional source coverage. Previous catalogue preserved.")
    terque = next((f for f in restored if f["id"] == TERQUE and f["properties"]["source"].startswith("Copernicus EMS")), None)
    if not terque and not saved_only:
        terque = terque_feature(study, inputs)
    candidate = [terque, *official,
                 *[f for f in restored if f["properties"]["status"].startswith("Official")],
                 *[from_effis(study, item) for item in results],
                 *point_records(study, root / DIRECTORY / "inputs" / "reported-locations.geojson"),
                 *restored, *regional]
    events = merge_events(candidate, [*restored, *regional])
    share = {}
    for entry in events:
        parts = overlaps(entry, areas)
        if not parts:
            raise ValueError(f"No municipality found for {entry['id']}. Previous catalogue preserved.")
        share[entry["id"]] = parts
        # Keep the original geometry in the input cache. The displayed outline
        # is clipped to the approved territory and can differ from the full area.
        entry.pop("sourceGeometry", None)
    payload = {"type": "FeatureCollection", "features": events, "parts": share, "municipalities": names,
               "coverage": {"rediamYears": states, "rediamMinimumHa": 10, "effis": effis_state,
                            "checked": date.today().isoformat(), "failures": failures}}
    # A provider check alone must not invalidate monthly fire-break masks.
    payload["revision"] = signature([(f["id"], f["properties"]["eventRevision"]) for f in events])
    write_record(target, payload)
    report(len(years) + 2, f"Published {len(events)} fires in catalogue for {len(names)} municipalities.")
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--saved-only", action="store_true", help="Rebuild from the cached regional vector inputs")
    args = parser.parse_args()
    (args.archive / REGIONAL_FIRES).parent.mkdir(parents=True, exist_ok=True)
    with preparation_lock(args.archive / REGIONAL_FIRES):
        build(args.archive, saved_only=args.saved_only)
