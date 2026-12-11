"""An offline, 1:25,000-scale IGN reference for the approved study area."""

from hashlib import sha256

from archive import ArchiveWriter, read_manifest

COMMAND = "andarax-mtn25"
ARCHIVE = "andarax.mtn25.sqlite"
LAYER = "mtn25"
PREFIX = "andarax-mtn25-"
TITLE = "IGN topography · 1:25,000"
SOURCE = "https://centrodedescargas.cnig.es/CentroDescargas/mtn25-raster"


def ready_reference(root, bounds):
    path = root / ARCHIVE
    if not path.is_file():
        return None
    reference = read_manifest(path)
    west, south, east, north = reference["bounds"]
    if west <= bounds[0] and south <= bounds[1] and east >= bounds[2] and north >= bounds[3]:
        return reference
    return None


def build_reference(root, target):
    import json
    from osgeo import ogr
    from alhama import GROUP_BASE, layer
    from geodata import ANALYSIS_CRS, geometry_bounds, lonlat_bounds, transform_geometry
    from regional import region_topography

    base = read_manifest(root / "andarax.sqlite")
    if ready_reference(root, base["bounds"]):
        print(f"The offline {TITLE} map already covers the study area.", flush=True)
        return
    boundary = ogr.CreateGeometryFromJson(json.dumps(base["boundary"]))
    west, south, east, north = geometry_bounds(transform_geometry(boundary, 4326, ANALYSIS_CRS))
    margin = 1800
    extent = (west - margin, south - margin, east + margin, north + margin)
    bounds = lonlat_bounds(extent)
    revision = sha256(repr(extent).encode()).hexdigest()[:16]
    asset = PREFIX + revision
    print("Preparing the IGN 1:25,000 reference at 4 m per pixel.", flush=True)
    with ArchiveWriter(target, resume=True) as writer:
        prepared = region_topography(writer, {"utm": extent, "bounds": bounds}, asset=asset,
                                     context=True, cell=4, max_zoom=15)
        reference = layer(LAYER, TITLE, GROUP_BASE, "static", [prepared], "IGN / CNIG · MTN25", SOURCE,
                          note="Mapa Topográfico Nacional at 1:25,000, saved locally for this study area.",
                          resolution="4 m", referenceMap=True)
        writer.publish({
            **{key: base[key] for key in ("boundary", "start", "end")},
            "title": TITLE, "bounds": bounds, "base": LAYER, "defaultLayer": LAYER,
            "coverage": [], "revision": revision, "layers": [reference],
        })
    print(f"Published {TITLE} in {target.name}.", flush=True)
