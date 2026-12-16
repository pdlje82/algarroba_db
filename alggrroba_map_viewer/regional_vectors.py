"""Download and clip the AL20 soil survey and national watercourse inventory."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from osgeo import ogr, osr

from alhama import COVER_COLORS, GROUP_TERRAIN, GROUP_VEGETATION, GROUP_WATER, frame, historic_renderer, layer, qgis_painter
from geodata import ANALYSIS_CRS, crs, encode_display_tiles
from regional import clipped_bbox, fetch

SOIL_URL = "https://www.miteco.gob.es/content/dam/miteco/es/biodiversidad/temas/desertificacion-restauracion/cartografiamapasueloslucdemealmeria_tcm30-512288.zip"
HYDRO_URL = "https://api-features.idee.es/collections/watercourselink/items"
LAND_COVER = "https://www.juntadeandalucia.es/medioambiente/mapwms/REDIAM_MUCVA25_multitemporal"
LAND_YEARS = (1956, 1977, 1984, 1999, 2003, 2007)
SOIL_COLORS = (
    "#af9263", "#cba650", "#8ba06f", "#ad776b", "#97a9a4", "#cca897", "#aaa566", "#9d8db1",
    "#b4978d", "#73825c", "#e0b176", "#9c6d55", "#7498a6", "#a9ae80", "#c78565", "#806f89",
    "#8cac92", "#b57f93", "#d0bb89", "#8c806a", "#bcb19e", "#c6cb9d",
)


def download_soils(data_dir):
    directory = data_dir / "sources" / "reference"
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / "lucdeme-almeria.zip"
    if not file.is_file():
        pending = file.with_suffix(".tmp")
        pending.write_bytes(fetch(SOIL_URL, timeout=60))
        with ZipFile(pending) as archive:
            if "lucAlmeria_provincial.shp" not in archive.namelist():
                raise ValueError("The LUCDEME source is missing the Almería shapefile.")
        pending.replace(file)
    return file


def download_watercourses(data_dir, bounds, *, area="al20"):
    directory = data_dir / "sources" / "reference"
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / f"ign-watercourses-{area}-bbox.geojson"
    if file.is_file():
        return file
    params = {"f": "json", "limit": 1000, "bbox": clipped_bbox(bounds)}

    def page(offset):
        return json.loads(fetch(HYDRO_URL, {**params, "offset": offset}, timeout=55))

    first = page(0)
    matched = first["numberMatched"]
    submitted = [first]
    with ThreadPoolExecutor(max_workers=4) as executor:
        submitted.extend(executor.map(page, range(1000, matched, 1000)))
    features = {}
    for result in submitted:
        if result["numberMatched"] != matched:
            raise ValueError("The IGN inventory changed while downloading the regional subset. Retry the download.")
        for feature in result["features"]:
            features[feature["id"]] = feature
    if len(features) * 2 != matched and len(features) != matched:
        raise ValueError(f"IGN pagination returned {len(features)} unique watercourses against {matched} rows.")
    pending = file.with_suffix(".tmp")
    pending.write_text(json.dumps({"type": "FeatureCollection", "features": list(features.values())},
                                  ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    pending.replace(file)
    print(f"Downloaded {len(features):,} IGN watercourse links around the study area", flush=True)
    return file


def _saved_surveys(directory, area, bounds):
    """Reuse complete REDIAM strips, including the orchard study's eastern extension."""
    west, south, east, north = bounds
    own = "subsets.json" if area == "al20" else f"subsets-{area}.json"
    strips = []
    for name in dict.fromkeys([own, "subsets.json", "subsets-andarax-context-east.json"]):
        index = directory / name
        if not index.is_file():
            continue
        cached = json.loads(index.read_text(encoding="utf-8"))
        left, bottom, right, top = cached["bounds"]
        if bottom > south or top < north or left >= east or right <= west:
            continue
        paths = [directory / part for part in cached["parts"]]
        if not paths or any(p.resolve().parent != directory.resolve() or p.suffix != ".gpkg"
                            or not p.is_file() for p in paths):
            continue
        if left <= west and right >= east:
            return paths
        strips.append((left, right, paths))
    # Only a gap-free union spanning the entire requested height qualifies.
    result = []
    for left, right, paths in sorted(strips):
        if left <= west < right:
            result.extend(paths)
            west = right
            if west >= east:
                return list(dict.fromkeys(result))
    return []


def download_land_cover(data_dir, bounds, *, area="al20", stage=print):
    directory = data_dir / "sources" / "reference" / "rediam-land-cover"
    directory.mkdir(parents=True, exist_ok=True)
    index = directory / ("subsets.json" if area == "al20" else f"subsets-{area}.json")
    saved = _saved_surveys(directory, area, bounds)
    if saved:
        stage(f"Reusing {len(saved)} saved REDIAM land-cover subsets")
        return saved
    params = {
        "service": "WFS", "version": "1.1.0", "request": "GetFeature",
        "typeName": "mucva25_multitemporal", "srsName": "EPSG:25830",
    }

    paths = []

    def divide(box, level):
        west, south, east, north = box
        cx, cy = (west + east) / 2, (south + north) / 2
        for quarter in ((west, south, cx, cy), (cx, south, east, cy),
                        (west, cy, cx, north), (cx, cy, east, north)):
            collect(quarter, level + 1)

    def read(box, level, query, timeout):
        nonlocal split_timeout
        try:
            return fetch(LAND_COVER, query, timeout=timeout)
        except TimeoutError as error:
            # fetch already retried three times. Limit the extra work during
            # an outage and never fan out errors such as HTTP 429.
            if split_timeout or level >= 6:
                raise ValueError("REDIAM land-cover service did not respond. Resume to reuse saved subsets.") from error
            split_timeout = True
            stage("REDIAM is slow · trying four smaller land-cover requests")
            divide(box, level)
            return None

    split_timeout = False

    def collect(box, level=0):
        stage(f"Checking REDIAM land cover · subsets ready {len(paths)}")
        bbox = ",".join(f"{coordinate:.3f}" for coordinate in box) + ",EPSG:25830"
        payload = read(box, level, {**params, "bbox": bbox, "resultType": "hits"}, 60)
        if payload is None:
            return
        hits = ElementTree.fromstring(payload)
        if "numberOfFeatures" not in hits.attrib:
            raise ValueError(f"REDIAM did not return a feature count for {bbox}.")
        count = int(hits.attrib["numberOfFeatures"])
        if count == 0:
            return
        if count >= 5000:
            if level >= 6:
                raise ValueError(f"REDIAM still caps the feature count near {bbox} after dividing the request.")
            divide(box, level)
            return
        digest = sha256(bbox.encode()).hexdigest()[:14]
        output = directory / f"land-cover-{digest}.gpkg"
        if not output.is_file():
            stage(f"Reading REDIAM land cover · {count:,} features in this subset")
            response = read(box, level, {**params, "bbox": bbox, "outputFormat": "GeoPackage"}, 80)
            if response is None:
                return
            if not response.startswith(b"SQLite format 3\x00"):
                raise ValueError("REDIAM returned a response other than the requested GeoPackage.")
            pending = output.with_name(output.stem + "-pending.gpkg")
            pending.write_bytes(response)
            dataset = ogr.Open(str(pending))
            if dataset.GetLayer().GetFeatureCount() != count:
                raise ValueError(f"REDIAM returned fewer features than reported for {bbox}.")
            dataset = None
            pending.replace(output)
        stage(f"REDIAM land-cover subset verified · {count:,} features")
        paths.append(output)

    collect(bounds)
    if not paths:
        raise ValueError("REDIAM returned no regional land-cover geometries.")
    pending = index.with_suffix(".tmp")
    pending.write_text(json.dumps({"bounds": list(bounds), "parts": [path.name for path in paths]}), encoding="utf-8")
    pending.replace(index)
    return paths


def append_geometry(output, current, expected_name):
    kind = current.GetGeometryName()
    if kind == expected_name:
        output.AddGeometry(current)
    elif kind in ("MULTIPOLYGON", "MULTILINESTRING", "GEOMETRYCOLLECTION"):
        for member in current:
            append_geometry(output, member, expected_name)


def clip_vectors(path, layer_name, sources, source_epsg, cutline, polygon, identity_field=None):
    family = "POLYGON" if polygon else "LINESTRING"
    multitype = ogr.wkbMultiPolygon if polygon else ogr.wkbMultiLineString
    projection = crs(ANALYSIS_CRS)
    transformer = osr.CoordinateTransformation(crs(source_epsg), projection)
    selected_extent = cutline.GetEnvelope()
    cutline_source = cutline.Clone()
    cutline_source.Transform(osr.CoordinateTransformation(projection, crs(source_epsg)))
    west, east, south, north = cutline_source.GetEnvelope()
    target = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    clipped = target.CreateLayer(layer_name, srs=projection, geom_type=multitype)
    definition = sources[0].GetLayer().GetLayerDefn()
    for i in range(definition.GetFieldCount()):
        clipped.CreateField(definition.GetFieldDefn(i))
    clipped.StartTransaction()
    count = 0
    seen = set()
    for source in sources:
        source_layer = source.GetLayer()
        source_layer.SetSpatialFilterRect(west, south, east, north)
        for original in source_layer:
            identifier = original.GetField(identity_field) if identity_field else None
            if identity_field:
                if identifier is None:
                    raise ValueError(f"Missing {identity_field} in {layer_name} source feature.")
                if identifier in seen:
                    continue
                seen.add(identifier)
            geom = original.GetGeometryRef()
            if geom is None or geom.IsEmpty():
                continue
            shape = geom.Clone()
            shape.Transform(transformer)
            if not shape.IsValid():
                shape = shape.MakeValid()
            left, right, bottom, top = shape.GetEnvelope()
            if right < selected_extent[0] or left > selected_extent[1] or top < selected_extent[2] or bottom > selected_extent[3]:
                continue
            if not shape.Intersects(cutline):
                continue
            intersection = shape.Intersection(cutline)
            filtered = ogr.Geometry(multitype)
            append_geometry(filtered, intersection, family)
            if filtered.IsEmpty():
                continue
            feature = ogr.Feature(clipped.GetLayerDefn())
            feature.SetFrom(original)
            feature.SetGeometry(filtered)
            clipped.CreateFeature(feature)
            count += 1
    clipped.CommitTransaction()
    if count == 0:
        raise ValueError(f"No {layer_name} features intersect the study boundary.")
    target.FlushCache()
    return count


def clipped_values(writer, source_paths, layer_id, region):
    print(f"Clipping {layer_id} to the study area", flush=True)
    digest = sha256()
    for path in source_paths:
        with path.open("rb") as file:
            digest.update(file_digest(file, "sha256").digest())
    signature = digest.hexdigest()
    relative = Path("values") / writer.target.stem / f"al20-{layer_id}-{signature[:16]}.gpkg"
    target = writer.target.parent / relative
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.stem + "-building.gpkg")
        temp.unlink(missing_ok=True)
        identity_field = None
        if layer_id == "soils":
            sources = [ogr.Open(f"/vsizip/{source_paths[0].as_posix()}/lucAlmeria_provincial.shp")]
            # This edition has no PRJ. The ED50 interpretation was checked against the coast in the Alhama package.
            epsg = 23030
        else:
            sources = [ogr.Open(str(path)) for path in source_paths]
            epsg = 4326 if layer_id == "watercourses" else ANALYSIS_CRS
            if layer_id == "land-cover":
                identity_field = "OBJECTID"
        count = clip_vectors(temp, layer_id, sources, epsg, region["cutline"],
                             layer_id != "watercourses", identity_field)
        temp.replace(target)
    else:
        source = ogr.Open(str(target))
        count = source.GetLayer().GetFeatureCount()
    return target, {"path": relative.as_posix(), "table": layer_id, "crs": str(ANALYSIS_CRS), "featureCount": count}


def pack_reference_vectors(writer, region, *, soils=False, watercourses=False, land_cover=False, stage=print):
    from qgis.core import QgsApplication, QgsCategorizedSymbolRenderer, QgsFillSymbol, QgsLineSymbol
    from qgis.core import QgsRendererCategory, QgsSingleSymbolRenderer, QgsVectorLayer

    application = QgsApplication.instance()
    if application is None:
        application = QgsApplication([], False)
        application.initQgis()
    output = []
    for layer_id, selected in (("soils", soils), ("watercourses", watercourses), ("land-cover", land_cover)):
        if not selected:
            continue
        stage({"soils": "Checking MITECO soil data", "watercourses": "Checking IGN watercourses",
               "land-cover": "Checking REDIAM land-cover surveys"}[layer_id])
        data_dir = writer.target.parent
        if layer_id == "soils":
            sources = [download_soils(data_dir)]
        elif layer_id == "watercourses":
            sources = [download_watercourses(data_dir, region["bounds"], area=writer.target.stem)]
        else:
            sources = download_land_cover(data_dir, region["utm"], area=writer.target.stem, stage=stage)
        stage(f"Clipping {layer_id} to the study area")
        path, values = clipped_values(writer, sources, layer_id, region)
        vector = QgsVectorLayer(str(path) + "|layername=" + layer_id, layer_id, "ogr")
        if not vector.isValid():
            raise ValueError(f"Cannot render the clipped {layer_id} GeoPackage.")
        if layer_id == "soils":
            field = "NOM_D1_90"
            names = sorted(str(value) for value in vector.uniqueValues(vector.fields().indexOf(field)) if value)
            legend = [{"text": name, "color": SOIL_COLORS[i % len(SOIL_COLORS)]} for i, name in enumerate(names)]
            categories = [
                QgsRendererCategory(
                    item["text"], QgsFillSymbol.createSimple({"color": item["color"], "outline_style": "no"}), item["text"]
                ) for item in legend
            ]
            legend.append({"text": "Other mapped unit", "color": "#adad9f"})
            categories.append(QgsRendererCategory("", QgsFillSymbol.createSimple({"color": "#adad9f", "outline_style": "no"}),
                                                   "Other mapped unit"))
            vector.setRenderer(QgsCategorizedSymbolRenderer(field, categories))
            source_title, title, group, url = "MITECO · LUCDEME Almería (2004)", "Regional soils", GROUP_TERRAIN, SOIL_URL
            note = "Province soil survey at 1:100,000, displayed by first dominant soil. Source attributes are retained."
        elif layer_id == "land-cover":
            frames = []
            for year in LAND_YEARS:
                stage(f"Rendering REDIAM land cover · {year}")
                field = f"DES_UC{year % 100:02d}"
                if vector.fields().indexOf(field) < 0:
                    raise ValueError(f"REDIAM source is missing the land-cover class for {year}.")
                styled = historic_renderer(vector, field)
                frames.append(encode_display_tiles(
                    writer, f"al20-land-cover-{year}",
                    frame(f"{year}-01-01", str(year), values={**values, "column": field}),
                    region["bounds"], 14, qgis_painter(styled),
                ))
            output.append(layer(
                layer_id, "Land-cover surveys", GROUP_VEGETATION, "event", frames,
                "Junta de Andalucía · REDIAM MUCVA25", LAND_COVER,
                note="Multitemporal source classes at 1:25,000. Display groups share a palette across years.",
                legend=[{"text": key, "color": color} for key, color in COVER_COLORS.items()], values=values,
            ))
            continue
        else:
            vector.setRenderer(QgsSingleSymbolRenderer(
                QgsLineSymbol.createSimple({"line_color": "#427f9c", "line_width": ".24"})
            ))
            legend = [{"text": "Mapped watercourse link", "color": "#427f9c"}]
            source_title, title, group, url = "IGN / CNIG · INSPIRE hydrography", "Mapped watercourses", GROUP_WATER, HYDRO_URL
            note = "National watercourse inventory. This layer shows mapped channels and connections within the study area."
        stage(f"Rendering {title.lower()}")
        asset = encode_display_tiles(writer, f"al20-{layer_id}", frame(), region["bounds"], 14, qgis_painter(vector))
        output.append(layer(layer_id, title, group, "static", [asset], source_title, url,
                            note=note, legend=legend, values=values))
    return output
