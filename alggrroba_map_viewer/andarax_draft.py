"""Prepare a topographic sketch of the proposed Alpujarra–Andarax study area."""

from datetime import date
from hashlib import sha256
import json
import shutil

from osgeo import gdal, ogr

from alhama import GROUP_BASE, geojson, layer
from andarax_boundary import TERQUE_SOURCE, local_bookmarks
from archive import ArchiveWriter, read_manifest
from geodata import ANALYSIS_CRS, crs, geometry_bounds, lonlat_bounds, make_raster, normalized_bounds, transform_geometry
from regional import AL20_SOURCE, IGN_FEATURES, IGN_TOPO, fetch, region_boundary, region_topography

CATCHMENTS = "https://gis.miteco.gob.es/geoserver/agua/wfs"
CATCHMENT_SOURCE = "https://www.miteco.gob.es/es/cartografia-y-sig/ide/descargas/agua/cuencas-y-subcuencas.html"
ANDALUSIAN_RIVERS = "https://www.ideandalucia.es/services/DERA_g3_hidrografia/wfs"
ANDALUSIAN_SOURCE = "https://www.juntadeandalucia.es/institutodeestadisticaycartografia/dega/datos-espaciales-de-referencia-de-andalucia-dera/descarga-de-informacion"
CRS_UTM = "urn:ogc:def:crs:EPSG::25830"
WESTERN_VALLEYS = ("Alcolea", "Bayárcal", "Paterna del Río")
EASTERN_TOWNS = ("Gádor", "Benahadux", "Pechina")
SOUTHERN_SLOPES = ("Dalías", "Felix", "Enix")
NORTHEASTERN_EDGE = ("Nacimiento", "Alboloduy", "Santa Cruz de Marchena", "Alsodux", "Alhabia", "Santa Fe de Mondújar")
LOWER_VALLEY_BUFFER = 3000
SOUTH_ELEVATION = 1000
RIOJA_BUFFER = 750


def write_json(path, data):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    pending.replace(path)


def cached_features(path, read, *, projected=False):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))["features"]
    features = read()
    if not features:
        raise ValueError(f"The source returned no geometries for {path.name}.")
    collection = {"type": "FeatureCollection", "features": features}
    if projected:
        collection["crs"] = {"type": "name", "properties": {"name": CRS_UTM}}
    write_json(path, collection)
    return features


def wfs(url, name, condition):
    result = json.loads(fetch(url, {
        "service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": name,
        "srsName": CRS_UTM, "outputFormat": "application/json", "CQL_FILTER": condition,
    }))
    if result.get("crs", {}).get("properties", {}).get("name") != CRS_UTM:
        raise ValueError(f"Unexpected coordinate system for {name}.")
    return result["features"]


def municipalities_for_extension():
    result = json.loads(fetch(IGN_FEATURES, {
        "f": "json", "limit": 100, "bbox": "-2.62,36.82,-2.25,37.15", "nationallevelname": "Municipio",
        "skipGeometry": "true", "properties": "nationalcode,nameunit,codnut3",
    }))
    ids = {feature["properties"]["nameunit"]: feature["id"] for feature in result["features"]
           if feature["properties"]["codnut3"] == "ES611"}
    names = (*EASTERN_TOWNS, "Rioja")
    if missing := set(names) - ids.keys():
        raise ValueError(f"IGN municipality catalog is missing: {', '.join(sorted(missing))}.")
    return [json.loads(fetch(f"{IGN_FEATURES}/{ids[name]}", {"f": "json"})) for name in names]


def shape(feature, epsg=ANALYSIS_CRS):
    geometry = ogr.CreateGeometryFromJson(json.dumps(feature["geometry"]))
    if epsg != ANALYSIS_CRS:
        geometry = transform_geometry(geometry, epsg, ANALYSIS_CRS)
    return geometry if geometry.IsValid() else geometry.MakeValid()


def polygon_parts(geometry):
    if geometry.IsEmpty():
        return
    name = geometry.GetGeometryName()
    if name == "POLYGON":
        yield geometry
    elif name in ("MULTIPOLYGON", "GEOMETRYCOLLECTION"):
        for part in geometry:
            yield from polygon_parts(part)


def dissolve(geometries):
    collection = ogr.Geometry(ogr.wkbMultiPolygon)
    for geometry in geometries:
        for part in polygon_parts(geometry):
            collection.AddGeometry(part)
    return collection.UnionCascaded() if collection.GetGeometryCount() else collection


def high_slopes(data_dir, al20, search_area, core):
    elevation = next(layer for layer in al20["layers"] if layer["id"] == "elevation")
    path = data_dir / elevation["frames"][0]["values"]["path"]
    extent = normalized_bounds(geometry_bounds(search_area), 80)
    dataset = gdal.Warp("", str(path), format="MEM", outputBounds=extent, xRes=80, yRes=80, resampleAlg="near")
    mask = make_raster(extent, (dataset.ReadAsArray() >= SOUTH_ELEVATION).astype("uint8"), nodata=0)
    pixels = mask.GetRasterBand(1)
    contours = ogr.GetDriverByName("Memory").CreateDataSource("")
    polygons = contours.CreateLayer("upper_slopes", crs(ANALYSIS_CRS), ogr.wkbPolygon)
    gdal.Polygonize(pixels, pixels, polygons, -1)
    nearby = core.Buffer(100)
    candidates = []
    for feature in polygons:
        if feature.GetGeometryRef().GetArea() < 100_000:
            continue
        clipped = feature.GetGeometryRef().Intersection(search_area)
        candidates.extend(part.Clone() for part in polygon_parts(clipped)
                          if part.GetArea() >= 100_000 and part.Intersects(nearby))
    return dissolve(candidates).SimplifyPreserveTopology(40).Intersection(search_area)


def draft_geometry(data_dir, folder, original, original_source, al20):
    municipalities = {item["properties"]["nameunit"]: shape(item, 4326)
                      for item in json.loads((data_dir / original_source).read_text(encoding="utf-8"))["features"]}
    major = cached_features(folder / "major-catchments.geojson", lambda: wfs(
        CATCHMENTS, "agua:cuencas_rios_comp_pfaf", "cod_pfafrio IN ('200136', '200138')"), projected=True)
    rivers = {feature["properties"]["cod_pfafrio"]: shape(feature) for feature in major}
    nacimiento = cached_features(folder / "nacimiento-catchment.geojson", lambda: wfs(
        CATCHMENTS, "agua:subcuencas_rios_comp_pfaf", "cod_pfafrio = '2001386'"), projected=True)
    north = dissolve(shape(feature) for feature in nacimiento)
    if not 640e6 < north.GetArea() < 690e6:
        raise ValueError("The Nacimiento catchment returned an unexpected area.")

    western = dissolve(municipalities[name] for name in WESTERN_VALLEYS).Intersection(rivers["200136"])
    core = original.Intersection(rivers["200138"]).Union(western).Difference(north).Difference(municipalities["Berja"])
    river = cached_features(folder / "andarax-river.geojson", lambda: wfs(
        ANDALUSIAN_RIVERS, "DERA_g3_hidrografia:g03_01_Rio", "codigo = 22506518"), projected=True)
    main_channel = shape(river[0])
    # Keep the lower-valley side of the old northeastern municipalities.
    northeast = dissolve(municipalities[name] for name in NORTHEASTERN_EDGE)
    core = core.Difference(northeast.Difference(main_channel.Buffer(LOWER_VALLEY_BUFFER)))
    slope_area = dissolve(municipalities[name] for name in SOUTHERN_SLOPES).Intersection(original)
    slopes = high_slopes(data_dir, al20, slope_area, core).Difference(core)

    new_municipalities = cached_features(folder / "lower-valley-municipalities.geojson", municipalities_for_extension)
    east = {item["properties"]["nameunit"]: shape(item, 4326) for item in new_municipalities}
    reach = east["Rioja"].Intersection(main_channel.Buffer(RIOJA_BUFFER))
    extension = dissolve([*(east[name] for name in EASTERN_TOWNS), reach])
    boundary = dissolve([core, slopes, extension]).Difference(north).Difference(municipalities["Berja"])
    # Remove sub-hectare slivers from intersections between independently digitised datasets.
    draft = dissolve(part for part in polygon_parts(boundary.MakeValid()) if part.GetArea() >= 10_000)
    draft = draft.Union(municipalities["Terque"])
    if draft.IsEmpty() or not draft.IsValid() or draft.GetArea() >= original.GetArea():
        raise ValueError("The proposed boundary did not produce a valid, smaller study area.")
    if any(draft.Intersection(east[name]).GetArea() < east[name].GetArea() * .99 for name in EASTERN_TOWNS):
        raise ValueError("The draft does not contain the three requested lower-valley municipalities.")
    return draft, slopes.Intersection(draft)


def build_preview(data_dir, target):
    folder = data_dir / "sources" / "andarax-draft"
    folder.mkdir(parents=True, exist_ok=True)
    original, source = region_boundary(data_dir)
    al20 = read_manifest(data_dir / "al20.sqlite")
    draft, slopes = draft_geometry(data_dir, folder, original, source, al20)
    boundary = geojson(transform_geometry(draft, ANALYSIS_CRS, 4326))
    geometry_path = folder / "boundary.geojson"
    write_json(geometry_path, {"type": "Feature", "geometry": boundary, "properties": {
        "name": "Alpujarra–Andarax boundary draft", "status": "Draft for review",
        "southSlopeMinimumMetres": SOUTH_ELEVATION, "riojaRiverBufferMetres": RIOJA_BUFFER,
        "northeastValleyBufferMetres": LOWER_VALLEY_BUFFER,
        "sources": [AL20_SOURCE, IGN_FEATURES, CATCHMENT_SOURCE, ANDALUSIAN_SOURCE, TERQUE_SOURCE],
    }})
    review_bounds = lonlat_bounds(geometry_bounds(draft))
    left, bottom, right, top = geometry_bounds(original.Union(draft))
    context = (left - 3200, bottom - 3200, right + 3200, top + 3200)
    asset = "andarax-draft-topo-" + sha256(repr(context).encode()).hexdigest()[:14]
    revision = sha256(json.dumps(boundary).encode()).hexdigest()[:16]
    print(f"Draft covers {draft.GetArea() / 1e6:,.0f} km². Preparing topographic context.", flush=True)
    staging = target.with_suffix(".partial")
    if target.is_file() and not staging.exists() and read_manifest(target)["layers"][0]["frames"][0]["asset"] == asset:
        copy = target.with_suffix(".copying")
        shutil.copyfile(target, copy)
        copy.replace(staging)
    with ArchiveWriter(target, resume=True) as writer:
        topo = region_topography(writer, {"utm": context, "bounds": lonlat_bounds(context)}, asset=asset, context=True)
        manifest = {
            "title": "Alpujarra–Andarax boundary draft", "subtitle": "Draft for review · Topographic preview",
            "bounds": review_bounds, "boundary": boundary, "base": "topography", "defaultLayer": "topography",
            "boundaryValues": {"path": geometry_path.relative_to(data_dir).as_posix(), "crs": "4326"},
            "start": "2017-01-01", "end": str(date.today()), "coverage": [], "revision": revision,
            "layers": [layer("topography", "Topographic preview", GROUP_BASE, "static", [topo], "IGN / CNIG", IGN_TOPO,
                             note="The topographic map extends around the study area so both boundaries can be compared.")],
            "boundaryPreview": {
                "previous": geojson(transform_geometry(original.SimplifyPreserveTopology(30), ANALYSIS_CRS, 4326)),
                "southSlope": geojson(transform_geometry(slopes.SimplifyPreserveTopology(30), ANALYSIS_CRS, 4326)),
                "squareKilometres": draft.GetArea() / 1e6,
                "notes": ["Northern edge follows the Sierra Nevada divide and narrows to the Andarax valley farther east.",
                          "Berja is excluded. The highlighted Gádor slopes use a provisional 1,000 m cutoff.",
                          "The lower valley includes Gádor, Benahadux and Pechina, with a river corridor through Rioja."],
            },
            "bookmarks": local_bookmarks([{"label": "Sierra Nevada", "position": [-2.948, 37.125], "zoom": 12},
                          {"label": "Laujar", "position": [-2.890, 36.995], "zoom": 12},
                          {"label": "Gádor slopes", "position": [-2.797, 36.854], "zoom": 12},
                          {"label": "Lower Andarax", "position": [-2.471, 36.940], "zoom": 12}]),
        }
        writer.publish(manifest)
    print(f"Published {target}", flush=True)
