"""Mainland reference inventories, sharing one clipped REDIAM archive across all six dates."""
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from osgeo import gdal, ogr, osr

from alhama import COVER_COLORS, GROUP_TERRAIN, GROUP_VEGETATION, GROUP_WATER, classify_cover, frame, layer
from archive import read_manifest, read_record
from geodata import (ANALYSIS_CRS, DISPLAY_CRS, MIN_ZOOM, IndexedRamp, crs, display_tiles,
                     geometry_bounds, keep_values, raster_painter, rectangle, transform_geometry)
from regional import fetch
from regional_base_raster import _grid, _revision
from regional_vectors import (HYDRO_URL, LAND_COVER, LAND_YEARS, SOIL_COLORS, SOIL_URL, append_geometry,
                              download_land_cover, download_soils, download_watercourses)

GRANADA = SOIL_URL.rsplit("/", 1)[0] + "/cartografiamapasueloslucdemegranada_tcm30-512286.zip"
SOIL_INFO = "https://www.miteco.gob.es/es/biodiversidad/temas/desertificacion-restauracion/lucha-contra-la-desertificacion/lch_lucdeme.html"
ORCHARDS = [(0, "#515d62"), (1, "#e7ad45")]
FIELDS = {y: f"DES_UC{y % 100:02d}" for y in LAND_YEARS}


def _soil_files(root):
    almeria = download_soils(root)
    granada = almeria.with_name("lucdeme-granada.zip")
    if not granada.exists():
        temp = granada.with_suffix(".tmp")
        temp.write_bytes(fetch(GRANADA, timeout=100))
        with ZipFile(temp) as archive:
            if "lucgranada_provincial.shp" not in archive.namelist() or archive.testzip():
                raise ValueError("Check the LUCDEME Granada soil archive.")
        temp.replace(granada)
    return [almeria, granada]


def _subtract(box, old):
    """Cover box minus an already acquired rectangle without overlapping transfers."""
    w, s, e, n = box
    left, bottom, right, top = old
    x, y = max(w, left), max(s, bottom)
    a, b = min(e, right), min(n, top)
    if a <= x or b <= y:
        return [box]
    return [r for r in [(w,s,x,n), (a,s,e,n), (x,s,a,y), (x,b,a,n)] if r[2] > r[0] and r[3] > r[1]]


def _sources(root, region, product, stage):
    if product == "soils":
        stage("Checking LUCDEME soil surveys for Granada and Almería")
        return _soil_files(root)
    land = product == "land"
    pending = [tuple(region["utm" if land else "bounds"])]
    cutline = region["cutline"] if land else transform_geometry(region["cutline"], ANALYSIS_CRS, 4326)
    directory = root / "sources/reference"
    paths = []
    for area in ("al20", "andarax", "andarax-context-east"):
        if land:
            folder = directory / "rediam-land-cover"
            index = read_record(folder / ("subsets.json" if area == "al20" else f"subsets-{area}.json"))
            parts = [folder / p for p in index.get("parts", ())]
            if not parts or any(p.suffix != ".gpkg" or p.resolve().parent != folder or not p.is_file() for p in parts):
                continue
            bounds = index["bounds"]
        else:
            parts = [directory / f"ign-watercourses-{area}-bbox.geojson"]
            if not parts[0].is_file() or not (root / f"{area}.sqlite").is_file():
                continue
            bounds = read_manifest(root / f"{area}.sqlite")["bounds"]
        paths.extend(parts)
        pending = [part for box in pending for part in _subtract(box, bounds)]
    # Only request strips intersecting approved land. Each strip has a stable on-disk checkpoint.
    boxes = []
    for box in pending:
        outside = cutline.Intersection(rectangle(box))
        if not outside.IsEmpty() and outside.GetDimension() == 2:
            boxes.append(geometry_bounds(outside))
    label = "REDIAM" if land else "IGN watercourse"
    stage(f"Reusing {len(paths)} saved {label} subsets")
    for i, box in enumerate(boxes):
        stage(f"Checking {label} extension {i+1} of {len(boxes)}", i, len(boxes))
        key = "mainland-" + sha256(repr(box).encode()).hexdigest()[:16]
        if land:
            paths.extend(download_land_cover(root, box, area=key, stage=stage))
        else:
            paths.append(download_watercourses(root, box, area=key))
    return list(dict.fromkeys(paths))


def _open(path, product):
    if product == "soils":
        stem = "lucgranada" if path.name == "lucdeme-granada.zip" else "lucAlmeria"
        return ogr.Open(f"/vsizip/{path.as_posix()}/{stem}_provincial.shp")
    return ogr.Open(str(path))


def _clip(paths, target, region, product, table, stage):
    """Store the union of original attributes and a shared display column for each provincial soil key."""
    area = region["cutline"]
    prepared = area.CreatePreparedGeometry()
    lines = product == "rivers"
    source_crs = {"land": ANALYSIS_CRS, "rivers": 4326, "soils": 23030}[product]
    transform = osr.CoordinateTransformation(crs(source_crs), crs(ANALYSIS_CRS))
    bounds = geometry_bounds(transform_geometry(area, ANALYSIS_CRS, source_crs))
    seen = set()
    kind = ogr.wkbMultiLineString if lines else ogr.wkbMultiPolygon
    identity = {"land": "OBJECTID", "rivers": "id"}.get(product)
    with ogr.GetDriverByName("GPKG").CreateDataSource(str(target)) as dst:
        out = dst.CreateLayer(table, crs(ANALYSIS_CRS), kind)
        if product == "soils":
            out.CreateField(ogr.FieldDefn("dominant", ogr.OFTString))
            out.CreateField(ogr.FieldDefn("survey", ogr.OFTString))
        for index, path in enumerate(paths):
            stage(f"Clipping {table} · source {index+1} of {len(paths)}", index, len(paths))
            with _open(path, product) as src:
                source = src.GetLayer()
                if lines and source.GetFeatureCount() == 0:
                    continue
                if product == "land" and (source.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)
                                          or any(source.FindFieldIndex(f, True) < 0 for f in FIELDS.values())):
                    raise ValueError(f"{path.name} requires all six REDIAM survey years in EPSG 25830.")
                definition = source.GetLayerDefn()
                for i in range(definition.GetFieldCount()):
                    field = definition.GetFieldDefn(i)
                    if out.FindFieldIndex(field.GetName(), True) < 0:
                        out.CreateField(field)
                source.SetSpatialFilterRect(*bounds)
                out.StartTransaction()
                for feature in source:
                    if identity:
                        key = feature.GetField(identity)
                        if key is None:
                            raise ValueError(f"Missing {identity} in {table} inventory.")
                        if key in seen:
                            continue
                        seen.add(key)
                    original = feature.GetGeometryRef()
                    if not original or original.IsEmpty():
                        continue
                    shape = original.Clone()
                    shape.Transform(transform)
                    shape.FlattenTo2D()
                    if not prepared.Intersects(shape):
                        continue
                    if not lines and not shape.IsValid():
                        shape = shape.MakeValid()
                    if not prepared.Contains(shape):
                        shape = shape.Intersection(area)
                    clipped = ogr.Geometry(kind)
                    append_geometry(clipped, shape, "LINESTRING" if lines else "POLYGON")
                    if clipped.IsEmpty():
                        continue
                    row = ogr.Feature(out.GetLayerDefn())
                    row.SetFrom(feature)
                    if product == "soils":
                        almeria = source.FindFieldIndex("NOM_D1_90", True) >= 0
                        row.SetField("dominant", feature.GetField("NOM_D1_90" if almeria else "NOMDOM1") or "")
                        row.SetField("survey", "Almería 2004" if almeria else "Granada 2006")
                    row.SetGeometry(clipped)
                    out.CreateFeature(row)
                    # The next province may add fields. No live feature can
                    # reference the old definition while the schema changes.
                    row = None
                out.CommitTransaction()
        if not out.GetFeatureCount():
            raise ValueError(f"No {table} features intersect the approved mainland.")


def _values(writer, paths, revision, region, product, table, stage):
    relative = Path("values") / writer.target.stem / f"base-{product}-{revision}.gpkg"
    target = writer.target.parent / relative
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.stem + "-building.gpkg")
        temporary.unlink(missing_ok=True)
        _clip(paths, temporary, region, product, table, stage)
        temporary.replace(target)
    with ogr.Open(str(target)) as source:
        count = source.GetLayer().GetFeatureCount()
    return target, dict(path=relative.as_posix(), table=table, featureCount=count, crs=str(ANALYSIS_CRS))

def _image(bounds, width, height, epsg=ANALYSIS_CRS):
    west, south, east, north = bounds
    raster = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    raster.SetGeoTransform((west, (east-west)/width, 0, north, 0, -(north-south)/height))
    raster.SetProjection(crs(epsg).ExportToWkt())
    return raster


def _water_painter(source):
    ramp = IndexedRamp([(0, "#427f9c"), (1, "#427f9c")])
    def paint(extent, width, height):
        output = _image(extent, width, height, DISPLAY_CRS)
        source.SetSpatialFilterRect(*geometry_bounds(transform_geometry(rectangle(extent), DISPLAY_CRS, ANALYSIS_CRS)))
        gdal.RasterizeLayer(output, [1], source, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
        return ramp.image(output.ReadAsArray())
    return paint


def _links(root, source, codes):
    """Count intersecting links without treating the space between waterways as missing."""
    counts = {}
    if codes:
        for item in read_record(root / "regional/municipalities.geojson")["features"]:
            code = item["properties"]["id"]
            if code in codes:
                shape = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
                source.SetSpatialFilter(transform_geometry(shape, 4326, ANALYSIS_CRS))
                counts[code] = {"features": source.GetFeatureCount()}
        source.SetSpatialFilter(None)
    return counts


def _coverage(codes, towns, raster):
    counts = np.zeros(len(codes)+1, dtype="int64")
    totals = counts.copy()
    for y in range(0, raster.RasterYSize, 256):
        area = towns[y:y+256]
        valid = raster.ReadAsArray(0, y, raster.RasterXSize, len(area)) != 255
        totals += np.bincount(area.ravel(), minlength=len(totals))
        counts += np.bincount(area[valid], minlength=len(counts))
    return {code: dict(cells=int(totals[i]), valid=int(counts[i]))
            for i, code in enumerate(codes, 1)}


def _expression(ds, table, column, orchard=False):
    """Keep unknown units transparent even when a neighbouring survey has a class."""
    known = f"""TRIM("{column}") NOT IN ('','0')"""
    if orchard:
        # Match the existing orchard study. Woody mosaics are other surveyed land.
        return ("CASE WHEN DES_UC07 LIKE '%: OLIVAR' OR DES_UC07 LIKE '%: OLIVOS' OR "
                "DES_UC07 LIKE '%: CITRICOS' OR DES_UC07 LIKE '%: CÍTRICOS' OR DES_UC07 LIKE '%: FRUTALES%' "
                "THEN 1 ELSE 0 END",
                known, [{"text": name, "color": color}
                        for name, (_, color) in zip(("Other surveyed land", "Orchards"), ORCHARDS)])
    classes = ds.ExecuteSQL(f'SELECT DISTINCT "{column}" FROM "{table}" WHERE {known}', dialect="SQLITE")
    values = sorted(f.GetField(0) for f in classes)
    ds.ReleaseResultSet(classes)
    labels = values if table == "soils" else list(COVER_COLORS)
    if not values or len(labels) >= 255:
        raise ValueError(f"Unexpected number of mapped categories for {column}.")
    legend = [{"text": name, "color": SOIL_COLORS[i % len(SOIL_COLORS)] if table == "soils" else COVER_COLORS[name]}
              for i, name in enumerate(labels)]
    terms = []
    for value in values:
        label = value if table == "soils" else classify_cover(value)
        escaped = value.replace("'", "''")
        terms.append(f"WHEN '{escaped}' THEN {labels.index(label)}")
    return f'CASE "{column}" ' + " ".join(terms) + " ELSE 255 END", known, legend


def _polygon_grid(ds, table, column, bounds, mask, orchard=False):
    expression, known, legend = _expression(ds, table, column, orchard)
    rows = ds.ExecuteSQL(f'SELECT geom, {expression} AS category FROM "{table}" WHERE {known}', dialect="SQLITE")
    height, width = mask.shape
    raster = _image(bounds, width, height)
    band = raster.GetRasterBand(1)
    band.SetNoDataValue(255)
    band.Fill(255)
    try:
        gdal.RasterizeLayer(raster, [1], rows, options=["ATTRIBUTE=category"])
    finally:
        ds.ReleaseResultSet(rows)
    count = 0
    for start in range(0, height, 512):
        inside = mask[start:start+512]
        cells = band.ReadAsArray(0, start, width, len(inside))
        cells[~inside] = 255
        count += int(np.count_nonzero(cells != 255))
        band.WriteArray(cells, 0, start)
    if not count:
        raise ValueError(f"No mapped mainland units for {column}.")
    if orchard:
        band.SetDescription("Orchard context")
        band.SetUnitType("class")
        raster.SetMetadata({"SOURCE": "REDIAM MUCVA25", "SURVEY": "2007 survey"})
    return raster, count, legend


def _write(writer, asset, region, spec, paint, stage, label, index, total):
    spec.update(asset=asset, minZoom=MIN_ZOOM, maxZoom=14)
    def tiles():
        last = None
        for tile in display_tiles(region["bounds"], 14, paint, strip_rows=3):
            if tile[0] != last:
                last = tile[0]
                stage(f"Rendering {label} · zoom {last} of 14", index, total)
            yield tile
    with writer.write_asset(asset, spec) as save:
        save(tiles())
    return spec


def pack(writer, region, product, stage):
    codes = region.get("ids", [])
    towns = None
    table = {"soils": "soils", "land": "land-cover", "rivers": "watercourses"}[product]
    paths = _sources(writer.target.parent, region, product, stage)
    revision = _revision(region, ("vector-v1", [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in paths]))
    path, values = _values(writer, paths, revision, region, product, table, stage)
    stage(f"Checking {values['featureCount']:,} local {table} features")
    with ogr.Open(str(path)) as ds:
        if product == "rivers":
            asset = f"base-rivers-{revision}"
            saved = writer.asset(asset)
            if not saved:
                source = ds.GetLayer()
                spec = frame(values=values, featureCount=values["featureCount"],
                             municipalCoverage=_links(writer.target.parent, source, codes))
                saved = _write(writer, asset, region, spec, _water_painter(source), stage, table, 0, 1)
            stage("Watercourses ready", 1, 1)
            return [layer(table, "Mapped watercourses", GROUP_WATER, "static", [saved],
                          "IGN / CNIG · INSPIRE hydrography", HYDRO_URL, values=values,
                          note="Mapped channels and links. The inventory includes intermittent waterways.",
                          legend=[{"text": "Mapped watercourse link", "color": "#427f9c"}])]
        bounds, mask = _grid(region, 10)
        total = int(mask.sum())
        land = product == "land"
        tasks = [*FIELDS, "orchards"] if land else ["soils"]
        frames = []
        for i, key in enumerate(tasks):
            asset = f"base-{product}-{key}-{revision}"
            column = FIELDS.get(key, "DES_UC07" if land else "dominant")
            orchard = key == "orchards"
            label = str(key)
            saved = writer.asset(asset)
            if saved:
                if key == "soils":
                    _, _, legend = _expression(ds, table, column)
            else:
                stage(f"Checking survey coverage · {label}", i, len(tasks))
                raster, count, legend = _polygon_grid(ds, table, column, bounds, mask, orchard)
                palette = [(j, category["color"]) for j, category in enumerate(legend)]
                if len(palette) == 1:
                    palette.append((1, palette[0][1]))
                info = frame(coverage=round(100*count/total, 5), validCells=count, totalCells=total,
                             coverageResolution=10, values={**values, "column": column})
                if codes and not orchard:
                    if towns is None:
                        from regional_base import _town_grid
                        towns = _town_grid(writer.target.parent, raster, codes)
                    info["municipalCoverage"] = _coverage(codes, towns, raster)
                if orchard:
                    info.update(captured="2007-07-01", label="2007 survey", year=2007, interval="year",
                                periodStart="2007-01-01", periodEnd="2007-12-31", survey="2007 survey",
                                dataSource="REDIAM MUCVA25", values=keep_values(writer.target, asset, raster))
                elif land:
                    info.update(captured=f"{key}-01-01", label=label, year=key)
                saved = _write(writer, asset, region, info, raster_painter(raster, palette), stage, label, i, len(tasks))
                del raster
            stage(f"{label} ready", i+1, len(tasks))
            frames.append(saved)
    if not land:
        return [layer("soils", "Regional soils", GROUP_TERRAIN, "static", frames,
                      "MITECO · LUCDEME Almería (2004) and Granada (2006)", SOIL_INFO, values=values,
                      note="First dominant soil at 1:100,000. Both provincial archives use assumed ED50 / UTM 30N. "
                           "Areas without a named dominant soil stay blank. Original attributes are retained.",
                      legend=legend)]
    return [
        layer("land-cover", "Land-cover surveys", GROUP_VEGETATION, "event", frames[:-1],
              "Junta de Andalucía · REDIAM MUCVA25", LAND_COVER, values=values,
              note="Multitemporal source classes at 1:25,000. Display groups share a palette across years. "
                   "Unclassified survey units stay blank.",
              legend=[{"text": key, "color": color} for key, color in COVER_COLORS.items()]),
        layer("eco-orchards", "Orchard context · 2007", GROUP_VEGETATION, "static", [frames[-1]],
              "REDIAM · MUCVA25 land cover", LAND_COVER, resolution=10, unit="class",
              note="Orange marks explicit olive, citrus and fruit cultivation in 2007. Grey includes other "
                   "surveyed classes and ambiguous woody mosaics. Blank means no class. Current land use can differ.",
              legend=[{"text": name, "color": color}
                      for name, (_, color) in zip(("Other surveyed land", "Orchards"), ORCHARDS)]),
    ]
