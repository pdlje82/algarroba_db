"""Materialize official unsimplified municipal footprints for local regional jobs."""
import json
from pathlib import Path
from archive import write_record
from regional import IGN_FEATURES, fetch
from geodata import transform_geometry
from osgeo import ogr
from study_boundaries import QUERY, project

SNAPSHOT = Path(__file__).parent / "src" / "study-boundaries.json"


def display_mesh():
    """Keep neighbouring edges identical when converting the small display mesh."""
    items = json.loads(SNAPSHOT.read_bytes())["municipalities"]
    for item in items:
        source = ogr.CreateGeometryFromJson(json.dumps(dict(type="MultiPolygon", coordinates=item.pop("polygons"))))
        projected = transform_geometry(source, 25830, 4326)
        item["geometry"] = json.loads(projected.ExportToJson(options=["COORDINATE_PRECISION=6"]))
        item.pop("center")
    return {"items": items}


def display(root):
    target = root / "regional" / "display.json"
    if not target.is_file() or target.stat().st_mtime < SNAPSHOT.stat().st_mtime:
        write_record(target, display_mesh())


def prepare(root):
    path = root / "regional" / "municipalities.geojson"
    expected = {item["id"]: item for item in json.loads(SNAPSHOT.read_bytes())["municipalities"]}
    if path.exists():
        features = json.loads(path.read_bytes())["features"]
        if {f["properties"]["id"] for f in features} == expected.keys():
            display(root)
            return path
        raise ValueError("Check existing municipal boundaries before changing the regional catalogue.")
    source = json.loads(fetch(IGN_FEATURES, QUERY))
    features = []
    for entry in source["features"]:
        code = entry["properties"]["nationalcode"]
        known = expected[code]
        if (known["name"] != entry["properties"]["nameunit"]
                or abs(project(entry["geometry"]).area / 1e6 - known["area"]) > .001):
            raise ValueError("IGN boundaries changed. Review the study area before processing.")
        features.append({"type": "Feature", "id": code, "geometry": entry["geometry"],
                         "properties": {k: known[k] for k in ("id", "name", "province", "proposed", "area", "overlap")}})
    if len(features) != len(expected) or {item["id"] for item in features} != expected.keys():
        raise ValueError("Incomplete IGN catalogue. Retry the regional preparation.")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_record(path, dict(type="FeatureCollection", source=IGN_FEATURES, features=features))
    display(root)
    return path


if __name__ == "__main__":
    import sys
    print(prepare(Path(sys.argv[1])))
