"""Rebuild the Sierra de Gádor plantation overlay using QGIS Python.

The polygons are inventory stands, never a project cadastre. The MFE50 Almería
archive's ESMAGRAMAMFE502013013104.xml identifies 2001–02 SIGPAC photography
and 2005 fieldwork. The December 2025 Natura 2000 site only defines our mask.

Run python-qgis-ltr.bat -B gador_plantations.py [--offline] from the viewer.
The source ZIPs live in the map archive. Only the derived GeoJSON ships.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from osgeo import ogr

from archive import checksum, data_directory
from geodata import ANALYSIS_CRS, transform_geometry

DATA_URL = "https://www.miteco.gob.es/content/dam/miteco/es/biodiversidad/servicios/banco-datos-naturaleza/"
CATALOG = "https://www.miteco.gob.es/es/biodiversidad/servicios/banco-datos-naturaleza/informacion-disponible/"
MFE_PAGE = CATALOG + "mfe50_descargas_andalucia.html"
SITE_PAGE = CATALOG + "rednatura_2000_desc.html"
SITE_CODE = "ES6110008"
OUTPUT = Path(__file__).parent / "data/gador-plantations.geojson"
MFE = ("MFE50_04_tcm30-200073.zip", "mfe50_04.shp",
       "93a61c2abe526cff27165b66a813f831bc5111eccf984cad4cedfec699460d59")
SITE = ("3-rn2000/n2000_2025_shp.zip", "n2000_spatial_es_pibal_proy_end25.shp",
        "0b35e4f6ec7ab198f51cd66705a090a496d5b98f9203c825b499a9f8ebbb2cbd")

# ID_FORARB describes a stand, whereas SP1 may just be the first species
# in a mixture. Never present the mixed or sparse classes as pure pine.
GROUPS = (
    ("black-pine", "Black pine", "Pinus nigra", (25,)),
    ("aleppo-pine", "Aleppo pine", "Pinus halepensis", (24,)),
    ("maritime-pine", "Maritime pine", "Pinus pinaster", (61,)),
    ("scots-pine", "Scots pine", "Pinus sylvestris", (21,)),
    ("mixed-open", "Mixed and open stands", "Conifers or conifers with broadleaves", (393, 403, 592, 593)),
)


def source(folder, spec, offline):
    """Keep downloads out of the viewer, pin revisions and reuse intact files."""
    relative_url, member, expected = spec
    path = folder / Path(relative_url).name
    if not path.exists():
        if offline:
            raise FileNotFoundError(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=folder, delete=False) as out:
            pending = Path(out.name)
        try:
            with urlopen(DATA_URL + relative_url, timeout=120) as remote, pending.open("wb") as out:
                copyfileobj(remote, out)
            if checksum(pending) != expected:
                raise ValueError(f"Check the MITECO source revision for {relative_url}.")
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
    elif checksum(path) != expected:
        raise ValueError(f"Unexpected SHA-256 for cached file {path}.")
    ds = ogr.Open(f"/vsizip/{path.resolve().as_posix()}/{member}")
    if ds.GetLayer(0).GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS):
        raise ValueError(f"Expected EPSG:{ANALYSIS_CRS} in {member}.")
    return ds


def site_boundary(layer):
    layer.SetAttributeFilter(f"site_code = '{SITE_CODE}'")
    if layer.GetFeatureCount() != 1:
        raise ValueError("Expected one Natura 2000 boundary for Sierras de Gádor y Enix.")
    record = layer.GetNextFeature()
    return record.GetGeometryRef().Clone()


def _polygons(geometry):
    if geometry.GetGeometryName() == "POLYGON":
        if geometry.GetArea() > 0:
            yield geometry
    elif geometry.GetGeometryName() in ("MULTIPOLYGON", "GEOMETRYCOLLECTION"):
        for item in geometry:
            yield from _polygons(item)


def _geojson(shape):
    """Preserve shared edges. Orient the exterior rings counterclockwise."""
    projected = transform_geometry(ogr.ForceToMultiPolygon(shape.Clone()), ANALYSIS_CRS, 4326)
    data = json.loads(projected.ExportToJson(["COORDINATE_PRECISION=7"]))
    for polygon in data["coordinates"]:
        for i, ring in enumerate(polygon):
            signed = sum(p[0]*q[1] - p[1]*q[0] for p, q in zip(ring, ring[1:]))
            if (signed > 0) != (i == 0):
                ring.reverse()
    if not ogr.CreateGeometryFromJson(json.dumps(data)).IsValid():
        raise ValueError("Rounding changed the topology of the stand boundaries.")
    return data


def reconstruct(stands, site):
    # MFE50 TIPESTR 2 = Bosque Plantación. Do not select ordinary forests,
    # tree species alone, administrative areas or wildfire perimeters.
    stands.SetAttributeFilter("TIPESTR = 2")
    stands.SetSpatialFilter(site)
    by_class = defaultdict(list)
    for stand in stands:
        clipped = stand.GetGeometryRef().Intersection(site)
        parts = [p.Clone() for p in _polygons(clipped)]
        if parts:
            by_class[int(stand["ID_FORARB"])].append((int(stand["POLIGON"]), parts))

    features = []
    for key, name, species, codes in GROUPS:
        records = [row for code in codes for row in by_class.pop(code, [])]
        if not records:
            continue
        parts = ogr.Geometry(ogr.wkbMultiPolygon)
        for _, polygons in records:
            for polygon in polygons:
                parts.AddGeometry(polygon)
        merged = parts.UnionCascaded()
        props = dict(
            id="gador-mfe50-" + key, group="plantations", evidence="reconstructed", name=name,
            start="2001-01-01", period="2001–02 imagery · planting dates unknown",
            detail=f"{len(records)} forest inventory polygons in Sierras de Gádor y Enix. "
                   "Outlines estimate the extent of plantation stands at the survey date. "
                   "The original planting sites and surviving trees may differ.",
            method="MFE50 plantation forest (TIPESTR 2) grouped by forest type and clipped to "
                   "Natura 2000 site ES6110008. Field checks in 2005.",
            areaHa=round(merged.GetArea() / 10000, 2), species=species,
            source="MITECO · MFE50 Almería 1:50,000", url=MFE_PAGE,
            inventoryIds=sorted(identifier for identifier, _ in records),
        )
        features.append(dict(type="Feature", properties=props, geometry=_geojson(merged)))
    if not features or by_class:
        raise ValueError(f"Check the plantation classification. Unmapped types: {sorted(by_class)}")
    return dict(type="FeatureCollection", features=features, attribution={
        "publisher": "Ministerio para la Transición Ecológica y el Reto Demográfico (MITECO)",
        "forest": {"url": MFE_PAGE, "metadata": "ESMAGRAMAMFE502013013104", "updated": "2013-01-31"},
        "mask": {"url": SITE_PAGE, "site": SITE_CODE, "edition": "2025-12"},
        "method": "Geometries reconstructed from classified stands. Inventory IDs are MFE50 POLIGON "
                  "values. Areas computed in ETRS89 / UTM zone 30N before rounding.",
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use only the two cached source ZIP files.")
    parser.add_argument("--data-dir", type=Path, help="Override the local map archive directory.")
    args = parser.parse_args()
    folder = (args.data_dir or data_directory()) / "sources/andarax/gador"
    forest = source(folder, MFE, args.offline)
    sites = source(folder, SITE, args.offline)
    collection = reconstruct(forest.GetLayer(0), site_boundary(sites.GetLayer(0)))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(collection, separators=(",", ":"), ensure_ascii=False) + "\n",
                      encoding="utf-8", newline="\n")
    for feature in collection["features"]:
        p = feature["properties"]
        print(p["name"], len(p["inventoryIds"]), p["areaHa"], "ha")


if __name__ == "__main__":
    main()
