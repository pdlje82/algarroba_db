"""Prepare the offline OpenStreetMap overlay and surroundings for Andarax."""

from contextlib import closing
from hashlib import file_digest
import json
import math
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from osgeo import gdal, ogr, osr
import requests
from shapely import from_wkb, make_valid, prepare, to_wkb

from archive import preparation_lock
from geodata import ANALYSIS_CRS, DISPLAY_CRS, crs, transform_geometry

EXTRACT = "https://download.geofabrik.de/europe/spain/andalucia-latest.osm.pbf"
MIN_ZOOM, MAX_ZOOM = 7, 14
MARGIN = 20_000
# Minimum visible zoom per source layer. Never pack the dense track network at overview scale.
CONTEXT_LAYERS = {"main": 7, "roads": 9, "streets": 12, "paths": 11, "settlements": 9, "places": 7}
LAYERS = {**CONTEXT_LAYERS, **{"study-" + key: zoom for key, zoom in CONTEXT_LAYERS.items()}, "study-water": 8}
PLACE_RANK = {"city": 1, "town": 2, "village": 3, "hamlet": 4}
STUDY_LABEL_ZOOM = {1: 7, 2: 8, 3: 9, 4: 11}


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "md5").hexdigest()


def _download(root, report, refresh):
    directory = root / "sources" / "andarax" / "terrain"
    directory.mkdir(parents=True, exist_ok=True)
    if not refresh:
        for path in sorted(directory.glob("andalucia-*.osm.pbf"), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.name == f"andalucia-{_digest(path)}.osm.pbf":
                report("Reusing verified OpenStreetMap extract", 1, 1, path.name)
                return path

    report("Checking Geofabrik Andalucía", 0, 1)
    with requests.get(EXTRACT + ".md5", timeout=(10, 30)) as response:
        response.raise_for_status()
        digest = response.text.split(" ", 1)[0].strip().lower()
        if not re.fullmatch(r"[a-f0-9]{32}", digest):
            raise ValueError("Geofabrik did not provide a valid Andalucía checksum. Retry later.")
    path = directory / f"andalucia-{digest}.osm.pbf"
    if path.exists() and _digest(path) == digest:
        report("OpenStreetMap is up to date", 1, 1)
        return path
    pending = path.with_suffix(".part")
    if pending.exists() and _digest(pending) == digest:
        pending.replace(path)
        return path
    start = pending.stat().st_size if pending.exists() else 0
    headers = {"Range": f"bytes={start}-"} if start else {}
    with requests.get(EXTRACT, headers=headers, timeout=(15, 60), stream=True) as response:
        if response.status_code == 416:
            pending.unlink(missing_ok=True)
            raise ValueError("Geofabrik changed the extract. Retry to restart this download.")
        response.raise_for_status()
        if response.status_code == 206:
            if not response.headers.get("Content-Range", "").startswith(f"bytes {start}-"):
                raise ValueError("OpenStreetMap returned an unexpected download range. Retry later.")
        else:
            start = 0
        total = start + int(response.headers.get("Content-Length", 0))
        with pending.open("ab" if start else "wb") as stream:
            for block in response.iter_content(2**20):
                stream.write(block)
                amount = stream.tell()
                report("Downloading OpenStreetMap", amount, max(amount, total),
                       f"Geofabrik Andalucía · {amount / 2**20:.1f} MiB received")
    if _digest(pending) != digest:
        pending.unlink(missing_ok=True)
        raise ValueError("OpenStreetMap extract failed its checksum. Please retry.")
    pending.replace(path)
    return path


def _masks(boundary):
    region = ogr.CreateGeometryFromJson(json.dumps(boundary))
    outer = transform_geometry(region, 4326, ANALYSIS_CRS).Buffer(MARGIN)
    # Keep the original geographic geometry for the shared cutline.
    study = from_wkb(bytes(region.ExportToWkb()))
    extent = from_wkb(bytes(transform_geometry(outer, ANALYSIS_CRS, 4326).ExportToWkb()))
    prepare(study)
    prepare(extent)
    return study, extent


def _group(feature):
    road = (feature["highway"] or "").removesuffix("_link")
    if road in ("motorway", "trunk", "primary"):
        return "main"
    if road in ("secondary", "tertiary", "unclassified"):
        return "roads"
    if road in ("residential", "living_street", "service", "road", "pedestrian"):
        return "streets"
    if road in ("track", "path", "footway", "cycleway", "bridleway", "steps"):
        return "paths"
    if feature["waterway"] in ("river", "canal", "stream", "drain", "ditch"):
        return "water"
    return None


def _lines(group, geom):
    parts = geom.geoms if geom.geom_type == "GeometryCollection" else (geom,)
    for part in parts:
        if not part.is_empty and part.geom_type in ("LineString", "MultiLineString"):
            yield group, part, "", 0


def _features(source, study, extent, report):
    # Interleaved reading processes the PBF in one pass. A point spatial filter
    # would also drop way nodes, so only filter lines and polygons by bounds.
    with gdal.OpenEx(str(source), gdal.OF_VECTOR, allowed_drivers=["OSM"],
                     open_options=["INTERLEAVED_READING=YES"]) as dataset:
        for layer_name, where in (
                ("points", "name IS NOT NULL AND place IN ('city','town','village','hamlet')"),
                ("lines", "highway IS NOT NULL OR waterway IS NOT NULL"),
                ("multipolygons", "landuse='residential'"),
                ("other_relations", "1=0"), ("multilinestrings", "1=0")):
            layer = dataset.GetLayerByName(layer_name)
            layer.SetAttributeFilter(where)
            if layer_name in ("lines", "multipolygons"):
                layer.SetSpatialFilterRect(*extent.bounds)
        scanned = 0
        while True:
            feature, layer, fraction = dataset.GetNextFeature(include_pct=True)
            if not feature:
                break
            if scanned % 1000 == 0 or (scanned < 1000 and scanned % 100 == 0):
                # The driver can have read the entire file well before it
                # finishes unpacking pending ways and settlement outlines.
                report("Clipping OpenStreetMap", 0, 0,
                       f"{scanned:,} candidate features checked · {max(0, int(fraction * 100))}% of extract read")
            scanned += 1
            family = layer.GetName()
            group = {"points": "places", "multipolygons": "settlements"}.get(family)
            if family == "lines":
                group = _group(feature)
            if not group or not feature.GetGeometryRef():
                continue
            geom = from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))
            if not extent.intersects(geom):
                continue
            if group == "places":
                layer_name = "study-places" if study.covers(geom) else "places"
                yield layer_name, geom, feature["name"], PLACE_RANK[feature["place"]]
                continue
            if group == "settlements":
                # Take the original outline before clipping. Clipping a filled
                # polygon first would draw invented streets along the cutline.
                geom = (geom if geom.is_valid else make_valid(geom)).boundary
                if geom is None:
                    continue
            # Split crossing features once at the true boundary. In particular
            # no waterways are emitted outside, even with both views enabled.
            if study.covers(geom):
                yield from _lines("study-" + group, geom)
                continue
            if study.intersects(geom):
                yield from _lines("study-" + group, study.intersection(geom))
                if group in CONTEXT_LAYERS:
                    geom = geom.difference(study)
            if group in CONTEXT_LAYERS:
                yield from _lines(group, geom if extent.covers(geom) else extent.intersection(geom))


def _municipal_features(features, municipalities):
    """Keep ring layers unchanged. Assign every in-area geometry to its municipality."""
    from shapely import STRtree
    codes = sorted(municipalities)
    areas = [municipalities[code] for code in codes]
    for area in areas:
        prepare(area)
    tree = STRtree(areas)
    for group, geom, name, rank in features:
        if not group.startswith("study-"):
            yield group, geom, name, rank, None
            continue
        # A name exactly on a shared edge must appear only once. The same
        # tie-break determines which side owns a road along a boundary.
        candidates = sorted(tree.query(geom, predicate="intersects"))
        if rank:
            index = candidates[0] if candidates else tree.nearest(geom)
            if not candidates and geom.distance(areas[index]) > 1e-8:
                raise ValueError("A settlement does not match the approved municipal boundaries.")
            yield group, geom, name, rank, codes[index]
            continue
        remainder = geom
        for index in candidates:
            area = areas[index]
            if area.covers(remainder):
                yield group, remainder, name, rank, codes[index]
                break
            for _, line, _, _ in _lines(group, area.intersection(remainder)):
                yield group, line, name, rank, codes[index]
            if index != candidates[-1]:
                remainder = remainder.difference(area)
                if remainder.is_empty:
                    break


def _encode(path, features, study, report, municipalities=None):
    transform = osr.CoordinateTransformation(crs(4326), crs(DISPLAY_CRS))
    edges = study.boundary
    # Keep GDAL's intermediate per-feature SQL writes in memory. The final
    # MBTiles file still goes to disk and is verified before publication.
    options = ["FORMAT=MBTILES", "COMPRESS=NO", f"MINZOOM={MIN_ZOOM}", f"MAXZOOM={MAX_ZOOM}",
               "MAX_SIZE=2000000", "EXTENT=8192", "TEMPORARY_DB=:memory:"]
    counts = dict.fromkeys(LAYERS, 0)
    with gdal.GetDriverByName("MVT").Create(str(path), 0, 0, 0, gdal.GDT_Unknown, options) as tiles:
        layers = {}
        for group, zoom in LAYERS.items():
            kind = ogr.wkbPoint if group in ("places", "study-places") else ogr.wkbUnknown
            layers[group] = tiles.CreateLayer(group, crs(DISPLAY_CRS), kind, options=[f"MINZOOM={zoom}"])
            if municipalities and group.startswith("study-"):
                layers[group].CreateField(ogr.FieldDefn("nationalcode", ogr.OFTString))
            if kind == ogr.wkbPoint:
                layers[group].CreateField(ogr.FieldDefn("name", ogr.OFTString))
                layers[group].CreateField(ogr.FieldDefn("rank", ogr.OFTInteger))
                layers[group].CreateField(ogr.FieldDefn("label_zoom", ogr.OFTInteger))
        records = (_municipal_features(features, municipalities) if municipalities
                   else ((*record, None) for record in features))
        for group, geom, name, rank, code in records:
            layer = layers[group]
            item = ogr.Feature(layer.GetLayerDefn())
            if code is not None:
                item["nationalcode"] = code
            if rank:
                item["name"] = name
                item["rank"] = rank
                if group == "study-places":
                    # A village near the cutline still needs a readable name.
                    item["label_zoom"] = STUDY_LABEL_ZOOM[rank]
                else:
                    # Keep surrounding labels out of the study area.
                    half_width = min(128, 5 * len(name) + 8)
                    gap = max(geom.distance(edges), 1e-8)
                    item["label_zoom"] = math.ceil(math.log2(half_width * 360 / (512 * gap)))
            geometry = ogr.CreateGeometryFromWkb(to_wkb(geom))
            geometry.Transform(transform)
            item.SetGeometry(geometry)
            layer.CreateFeature(item)
            counts[group] += 1
        report("Encoding OpenStreetMap tiles", 0, 1, f"{sum(counts.values()):,} features in the study area and surroundings")
    return counts


def _store(source, target, report):
    with closing(sqlite3.connect(source)) as data, closing(sqlite3.connect(target)) as db:
        db.execute("CREATE TABLE tiles(z INTEGER, x INTEGER, y INTEGER, data BLOB, PRIMARY KEY(z,x,y)) WITHOUT ROWID")
        count = data.execute("SELECT COUNT(*) FROM tiles").fetchone()[0]
        if not count:
            raise ValueError("No OpenStreetMap tiles were generated.")
        rows = data.execute("SELECT zoom_level, tile_column, (1 << zoom_level) - 1 - tile_row, tile_data FROM tiles")
        written = 0
        while batch := rows.fetchmany(256):
            db.executemany("INSERT INTO tiles VALUES (?,?,?,?)", batch)
            written += len(batch)
            report("Saving offline OpenStreetMap", written, count, f"{written:,} of {count:,} tiles")
        db.commit()
        return count


def build_osm(root: Path, folder: Path, boundary: dict, report, refresh: bool = False, *,
              municipalities=None, current_extract=None):
    """Publish a complete study overlay and 20 km context together."""
    folder.mkdir(parents=True, exist_ok=True)
    # Original and municipal overlays share the same resumable extract.
    cache = root / "sources/andarax/terrain"
    cache.mkdir(parents=True, exist_ok=True)
    with preparation_lock(cache / "osm-source"):
        source = _download(root, report, refresh)
    if source.name == current_extract:
        # Extract names include the verified Geofabrik checksum.
        report("Regional OpenStreetMap is up to date", 1, 1, source.name)
        return None
    study, extent = _masks(boundary)
    report("Reading Geofabrik Andalucía", 0, 1, source.name)
    with TemporaryDirectory(dir=folder) as temp:
        mbtiles = Path(temp) / "context.mbtiles"
        result = Path(temp) / "osm.sqlite"
        counts = _encode(mbtiles, _features(source, study, extent, report), study, report, municipalities)
        if not all(counts.values()):
            raise ValueError("The Andalucía extract is missing expected map features. Refresh OpenStreetMap and retry.")
        tiles = _store(mbtiles, result, report)
        result.replace(folder / "osm.sqlite")
    return {"studyOverlay": True, "bounds": list(extent.bounds), "minZoom": MIN_ZOOM, "maxZoom": MAX_ZOOM, "features": counts,
            "tileCount": tiles, "source": EXTRACT, "extract": source.name, "marginMetres": MARGIN}
