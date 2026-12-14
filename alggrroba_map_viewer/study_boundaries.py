"""Generate the offline municipality preview with QGIS Python, independent of imports.

Run from the viewer directory with the path to the archive folder as the argument.
Simplified outlines are for display only. All areas use the original IGN polygons.
"""

import argparse
from datetime import date
import json
from pathlib import Path

from osgeo import ogr
from shapely import STRtree, from_wkb, get_parts, make_valid, set_precision
from shapely.ops import linemerge, polygonize, polylabel, unary_union

from andarax_boundary import boundary_key
from archive import read_manifest
from geodata import ANALYSIS_CRS, transform_geometry
from regional import IGN_FEATURES, MUNICIPALITIES, fetch

PROVINCES = {"ES611": "Almería", "ES614": "Granada"}
PROPOSAL = set(MUNICIPALITIES).union({
    "Almería", "Huércal de Almería", "Viator", "Rioja", "Tabernas", "Gádor", "Benahadux", "Pechina",
    "Gérgal", "Adra", "El Ejido", "Balanegra", "Vícar", "Roquetas de Mar", "La Mojonera", "Sorbas",
    "Níjar", "Carboneras", "Lucainena de las Torres", "Turrillas", "Uleila del Campo", "Senés",
    "Velefique", "Tahal", "Olula de Castro", "Castro de Filabres", "Bacares", "Trevélez", "Bérchules",
    "Ugíjar", "Alpujarra de la Sierra", "Nevada", "Válor", "Cádiar", "Murtas", "Turón", "Albondón",
    "Albuñol", "Juviles", "Lobras",
})
QUERY = {
    "f": "json", "limit": 200, "bbox": "-3.28,36.64,-1.89,37.28",
    "nationallevelname": "Municipio", "properties": "nameunit,nationalcode,codnut3",
}


def project(geometry):
    source = ogr.CreateGeometryFromJson(json.dumps(geometry))
    projected = transform_geometry(source, 4326, ANALYSIS_CRS)
    shape = from_wkb(bytes(projected.ExportToWkb()))
    if not shape.is_valid:
        # The saved Andarax outline contains a zero-width join. Keep its areal parts.
        shape = unary_union([part for part in get_parts(make_valid(shape)) if part.area])
    if shape.is_empty or not shape.is_valid or shape.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError("Invalid municipality or archive boundary.")
    return shape


def display_parts(shapes):
    # Simplify the shared edges once to avoid creating gaps and overlapping strips.
    edges = linemerge(unary_union([shape.boundary for shape in shapes]))
    lines = set_precision(edges.simplify(25), 1)
    original, owners = get_parts(shapes, return_index=True)
    index = STRtree(original)
    result = [[] for _ in shapes]
    seen = set()
    for part in polygonize(lines):
        matches = index.query(part, predicate="intersects")
        area, best = max(((original[i].intersection(part).area, i) for i in matches), default=(0, None))
        if not area or best in seen or not part.is_valid:
            raise ValueError("Could not match an IGN polygon to its simplified outline.")
        seen.add(best)
        result[owners[best]].append(part)
    if len(seen) != len(original) or not lines.is_simple:
        raise ValueError("Simplification changed the topology of municipal boundaries.")
    return result


def coordinates(parts):
    return [[[[round(x), round(y)] for x, y in ring.coords] for ring in [part.exterior, *part.interiors]]
            for part in sorted(parts, key=lambda item: -item.area)]


def snapshot(boundary):
    archive = project(boundary)
    data = json.loads(fetch(IGN_FEATURES, QUERY))
    features = sorted(data["features"], key=lambda f: f["properties"]["nationalcode"])
    if len(features) != data["numberMatched"] or len(features) != 119:
        raise ValueError("IGN catalogue changed or is incomplete. Check the preview extent before publishing.")
    shapes = [project(feature["geometry"]) for feature in features]
    rows = []
    for feature, shape, parts in zip(features, shapes, display_parts(shapes), strict=True):
        props = feature["properties"]
        name = props["nameunit"]
        center = polylabel(max(parts, key=lambda item: item.area), tolerance=40)
        rows.append({
            "id": props["nationalcode"], "name": name, "province": PROVINCES[props["codnut3"]],
            "proposed": name in PROPOSAL, "area": round(shape.area / 1e6, 4),
            "overlap": round(shape.intersection(archive).area / 1e6, 4),
            "center": [round(center.x), round(center.y)], "polygons": coordinates(parts),
        })
    if len({item["id"] for item in rows}) != len(rows):
        raise ValueError("Duplicate IGN municipality code.")
    missing = PROPOSAL.difference(item["name"] for item in rows)
    if missing or sum(item["proposed"] for item in rows) != 72:
        raise ValueError(f"Expected 72 municipalities in the proposal. Missing {sorted(missing)}.")
    return {
        "source": IGN_FEATURES, "date": date.today().isoformat(), "boundaryKey": boundary_key(boundary),
        "outline": coordinates(get_parts(set_precision(archive.simplify(25), 1))), "municipalities": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_folder", type=Path)
    args = parser.parse_args()
    base = read_manifest(args.archive_folder / "andarax.sqlite")
    preview = snapshot(base["boundary"])
    target = Path(__file__).parent / "src" / "study-boundaries.json"
    target.write_text(json.dumps(preview, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
