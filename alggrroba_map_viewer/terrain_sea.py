"""Rebuild the viewer's offline sea mask from a saved Geofabrik Andalucía extract."""

import argparse
import json
from pathlib import Path

from osgeo import gdal
from shapely import Point, box, from_wkb, set_precision, union_all
from shapely.geometry import mapping
from shapely.ops import polygonize

# Outside both local terrain outlines, but inside the Andalucía extract so
# that the mainland coastline meets the sides of the box at both ends.
FRAME = box(-3.60, 35.70, -1.62, 37.55)


def sea_geometry(source):
    shores, islands = [], []
    with gdal.OpenEx(str(source), gdal.OF_VECTOR, allowed_drivers=["OSM"],
                     open_options=["INTERLEAVED_READING=YES"]) as dataset:
        for name in ("points", "lines", "multipolygons", "multilinestrings", "other_relations"):
            layer = dataset.GetLayerByName(name)
            if name == "lines":
                layer.SetAttributeFilter("""other_tags LIKE '%"natural"=>"coastline"%'""")
            elif name == "multipolygons":
                layer.SetAttributeFilter("natural='coastline'")
            else:
                layer.SetAttributeFilter("1=0")
                continue
            layer.SetSpatialFilterRect(*FRAME.bounds)
        while True:
            feature, layer = dataset.GetNextFeature()
            if not feature:
                break
            shape = from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))
            (shores if layer.GetName() == "lines" else islands).append(shape)

    edges = union_all([FRAME.boundary, union_all(shores).intersection(FRAME)])
    water = next((p for p in polygonize(edges) if p.contains(Point(-2.6, 36.4))), None)
    if water is None or water.contains(Point(-2.6, 37.0)) or not islands:
        raise ValueError("Check that the coastline spans the map and includes the offshore islands.")
    # Keep islands and small coastal features while simplifying below the
    # finest relief display resolution. No elevation threshold is involved.
    return set_precision(water.difference(union_all(islands)).simplify(.00005), .00001)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extract", type=Path)
    args = parser.parse_args()
    gdal.UseExceptions()
    sea = sea_geometry(args.extract)
    feature = {"type": "Feature", "properties": {
        "source": "© OpenStreetMap contributors via Geofabrik Andalucía",
        "license": "ODbL 1.0", "url": "https://www.openstreetmap.org/copyright",
        "extract": args.extract.name,
    }, "geometry": mapping(sea)}
    target = Path(__file__).parent / "src" / "mediterranean.json"
    target.write_text(json.dumps(feature, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved {target.name} ({target.stat().st_size:,} bytes).")
