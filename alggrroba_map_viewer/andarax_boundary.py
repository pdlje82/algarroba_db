"""Version additions to the approved Andarax study area."""

from hashlib import sha256
import json
from uuid import uuid4

from archive import ArchiveWriter, read_manifest

# Interior points of the three outlines marked in the user's map.
MARKED_GAPS = ((-2.55559254, 36.93042342), (-2.73240958, 36.92010101), (-2.74849289, 36.91710001))


# IGN named places 2421165 (Barranco del Serbalillo) and 2809086 (Terque).
LOCAL_BOOKMARKS = (
    {"label": "Serbalillo", "position": [-2.557922113, 36.943115269], "zoom": 13},
    {"label": "Terque", "position": [-2.597013853, 36.98339492], "zoom": 14},
)
TERQUE_ID = "1174618"
TERQUE_SOURCE = "https://api-features.ign.es/collections/administrativeunit/items/" + TERQUE_ID


def local_bookmarks(existing):
    entries = {item["label"]: item for item in [*existing, *LOCAL_BOOKMARKS]}
    return list(entries.values())


def include_terque(root, geometry):
    from osgeo import ogr
    from regional import fetch

    cached = root / "sources" / "al20-municipalities.geojson"
    municipality = None
    if cached.is_file():
        collection = json.loads(cached.read_text(encoding="utf-8"))
        municipality = next((feature for feature in collection["features"] if str(feature.get("id")) == TERQUE_ID), None)
    if municipality is None:
        municipality = json.loads(fetch(TERQUE_SOURCE, {"f": "json"}))
    if municipality["properties"].get("nameunit") != "Terque":
        raise ValueError("The IGN feature for Terque has an unexpected name.")

    current = ogr.CreateGeometryFromJson(json.dumps(geometry))
    terque = ogr.CreateGeometryFromJson(json.dumps(municipality["geometry"]))
    if not terque.IsValid() or terque.IsEmpty():
        raise ValueError("The IGN boundary for Terque is invalid.")
    if terque.Difference(current).GetArea() <= 1e-14:
        return geometry
    updated = current.Union(terque)
    if updated is None or updated.IsEmpty() or not updated.IsValid():
        raise ValueError("Adding Terque produced an invalid study outline.")
    return json.loads(updated.ExportToJson())


def inside(point, ring):
    lon, lat = point
    result = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (x2 - x1) * (lat - y1) / (y2 - y1):
            result = not result
    return result


def fill_marked_gaps(geometry):
    parts = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    corrected = [[outside, *(ring for ring in holes if not any(inside(point, ring) for point in MARKED_GAPS))]
                 for outside, *holes in parts]
    return {**geometry, "coordinates": corrected[0] if geometry["type"] == "Polygon" else corrected}


def boundary_key(geometry):
    return sha256(json.dumps(geometry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:20]


def compatible_boundary(base, product):
    previous = product["boundary"]
    key = boundary_key(previous)
    return (base["boundary"] == previous or base.get("previousBoundaryKey") == key
            or key in base.get("previousBoundaryKeys", ()))


def revise_boundary(root, original, boundary, reason, *, sources=()):
    if boundary == original["boundary"]:
        return original
    old_values = original["boundaryValues"]
    old_path = root / old_values["path"]
    source = json.loads(old_path.read_text(encoding="utf-8"))
    if source["geometry"] != original["boundary"]:
        raise ValueError("The saved boundary differs from the published archive.")
    source["geometry"] = boundary
    properties = source["properties"]
    properties["revision"] = reason
    if sources:
        properties["sources"] = list(dict.fromkeys([*properties.get("sources", ()), *sources]))
    path = old_path.with_name(f"boundary-{boundary_key(boundary)}.geojson")
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    pending.replace(path)
    previous = boundary_key(original["boundary"])
    history = [*original.get("previousBoundaryKeys", ()), original.get("previousBoundaryKey"), previous]
    return {
        **original, "boundary": boundary, "revision": uuid4().hex[:16],
        "previousBoundaryKey": previous, "previousBoundaryValues": old_values,
        "previousBoundaryKeys": list(dict.fromkeys(key for key in history if key)),
        "boundaryValues": {"path": path.relative_to(root).as_posix(), "crs": "4326"},
    }


def publish_boundary(root, target):
    original = read_manifest(target)
    manifest = revise_boundary(root, original, fill_marked_gaps(original["boundary"]), "Included the marked interior areas")
    if manifest is original:
        print("The approved boundary already includes the marked areas.", flush=True)
        return
    with ArchiveWriter(target, append=True) as writer:
        writer.publish(manifest)
    print(f"Published the updated Andarax boundary in {target}.", flush=True)
