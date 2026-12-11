"""Extend the approved area to the interior gaps marked in the viewer."""

from hashlib import sha256
import json
from uuid import uuid4

from archive import ArchiveWriter, read_manifest

# Interior points of the three outlines marked in the user's map.
MARKED_GAPS = ((-2.55559254, 36.93042342), (-2.73240958, 36.92010101), (-2.74849289, 36.91710001))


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
    return base["boundary"] == previous or base.get("previousBoundaryKey") == boundary_key(previous)


def publish_boundary(root, target):
    original = read_manifest(target)
    boundary = fill_marked_gaps(original["boundary"])
    if boundary == original["boundary"]:
        print("The approved boundary already includes the marked areas.", flush=True)
        return
    old_values = original["boundaryValues"]
    old_path = root / old_values["path"]
    source = json.loads(old_path.read_text(encoding="utf-8"))
    if source["geometry"] != original["boundary"]:
        raise ValueError("The saved boundary differs from the published archive.")
    source["geometry"] = boundary
    source["properties"]["revision"] = "Included the marked interior areas"
    path = old_path.with_name(f"boundary-{boundary_key(boundary)}.geojson")
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    pending.replace(path)
    manifest = {
        **original, "boundary": boundary, "revision": uuid4().hex[:16],
        "previousBoundaryKey": boundary_key(original["boundary"]), "previousBoundaryValues": old_values,
        "boundaryValues": {"path": path.relative_to(root).as_posix(), "crs": "4326"},
    }
    with ArchiveWriter(target, append=True) as writer:
        writer.publish(manifest)
    print(f"Published the updated Andarax boundary in {target}.", flush=True)
