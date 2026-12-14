"""Import and clip documented wildfire footprints to the approved Andarax boundary."""

from concurrent.futures import ThreadPoolExecutor
from calendar import monthrange
from datetime import date
import gzip
import json
import shutil
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

from osgeo import ogr

from archive import read_record, write_record
from geodata import ANALYSIS_CRS, crs, transform_geometry
from ndvi_observations import signature
from regional import fetch
from satellite_progress import log_message
from wildfire_data import CATALOG, CEMS, DIRECTORY, EFFIS, GLOBFIRE, REDIAM

REDIAM_SERVICE = "https://www.juntadeandalucia.es/medioambiente/mapwms/REDIAM_perimetros_incendios_forestales"
EFFIS_SERVICE = "https://maps.effis.emergency.copernicus.eu/effis"
TERQUE_ZIP = ("https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR370/"
              "EMSR370_AOI01_GRA_PRODUCT_r1_RTP01_v1_vector.zip")
GLOBFIRE_DOWNLOAD = "https://data.effis.emergency.copernicus.eu/apps/country.profile/globfire_2014.gpkg.gz"
PROVINCE_2014 = ("https://data.effis.emergency.copernicus.eu/effis/reports-and-publications/annual-fire-reports/"
                 "Forest_fires_in_Europe_Middle_east_and_North_Africa_2014_final_pdf_YNHDYbP.pdf#page=63")
ALHAMA_END = "https://www.europapress.es/andalucia/almeria-00350/noticia-extinguido-incendio-sierra-gador-activo-pasado-martes-20140330180345.html"
TERQUE = "terque-2019-07-13"
ALHAMA = "alhama-2014-03-25"
NS = {"gml": "http://www.opengis.net/gml", "ms": "http://mapserver.gis.umn.edu/mapserver"}
REDIAM_YEARS = range(2008, 2026)


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def to_date(value):
    if value is not None:
        text = str(value).strip()[0:10]
        for fmt in (lambda: date.fromisoformat(text), lambda: date(int(text[6:]), int(text[3:5]), int(text[:2]))):
            try:
                return fmt().isoformat()
            except ValueError:
                continue
    return None


def number(value):
    try:
        result = float(str(value).replace(",", "."))
        return result if 0 < result < float("inf") else None
    except ValueError:
        return None


def local_perimeters(path, base):
    with ogr.Open(str(path)) as dataset:
        if dataset.GetLayerCount() != 1:
            raise ValueError(f"{path.name} must contain one annual perimeter layer.")
        layer = dataset.GetLayer()
        reference = layer.GetSpatialRef()
        if reference is None:
            raise ValueError(f"{path.name} needs a declared coordinate system.")
        study = ogr.CreateGeometryFromJson(json.dumps(base["boundary"]))
        study.AssignSpatialReference(crs(4326))
        study.TransformTo(reference)
        layer.SetSpatialFilter(study)
        result = []
        for record in layer:
            shape = record.GetGeometryRef()
            if not shape:
                continue
            shape = shape.Clone()
            shape.AssignSpatialReference(reference)
            shape.TransformTo(crs(4326))
            result.append({"geometry": json.loads(shape.ExportToJson()),
                           "fields": {key.casefold(): value for key, value in record.items().items()}})
        return result


def rediam_features(base, year, inputs, failures=None):
    path = inputs / f"rediam-{year}.json"
    try:
        for suffix in (".gpkg", ".shp", ".geojson"):
            local = inputs / f"rediam-{year}{suffix}"
            if local.is_file():
                results = local_perimeters(local, base)
                write_record(path, {"boundary": base["boundary"], "items": results})
                return results, "local"
        # WFS 1.0 accepts a longitude/latitude filter. Returned GML declares its native CRS.
        query = {"SERVICE": "WFS", "VERSION": "1.0.0", "REQUEST": "GetFeature",
                 "TYPENAME": f"ms:perim_incendios_{year}", "SRSNAME": "EPSG:4326",
                 "BBOX": ",".join(map(str, base["bounds"])) + ",EPSG:4326"}
        root = ElementTree.fromstring(fetch(REDIAM_SERVICE, query, timeout=30))
        if local_name(root.tag) != "FeatureCollection":
            raise ValueError(f"WFS returned {local_name(root.tag)}.")
        results = []
        for element in root.findall(".//gml:featureMember/*", NS):
            fields = {}
            shapes = []
            for child in element:
                if child.tag.startswith("{" + NS["ms"] + "}"):
                    fields[local_name(child.tag).casefold()] = child.text
                    for part in child:
                        geometry = ogr.CreateGeometryFromGML(ElementTree.tostring(part, encoding="unicode"))
                        if geometry and ogr.GT_Flatten(geometry.GetGeometryType()) in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
                            shapes.append(geometry)
            if not shapes:
                raise ValueError(f"An advertised {year} perimeter has no readable geometry.")
            shape = shapes[0]
            srs = next((part.attrib["srsName"] for part in element.iter()
                        if "srsName" in part.attrib and local_name(part.tag) != "Box"), "EPSG:4326")
            if srs.rsplit(":", 1)[-1] in ("3042", "25830"):
                shape = transform_geometry(shape, ANALYSIS_CRS, 4326)
            elif srs.rsplit(":", 1)[-1] != "4326":
                raise ValueError(f"Unexpected REDIAM coordinates for {year}.")
            results.append({"geometry": json.loads(shape.ExportToJson()), "fields": fields})
        write_record(path, {"boundary": base["boundary"], "items": results})
        return results, "current"
    except (OSError, RuntimeError, ValueError, ElementTree.ParseError) as error:
        if failures is not None:
            failures[str(year)] = str(error)[:200]
        saved = read_record(path)
        if saved.get("boundary") == base["boundary"]:
            return saved["items"], "cached"
        return [], "unavailable"


def effis_features(base, inputs, failures=None):
    path = inputs / "effis.json"
    try:
        query = {"service": "WFS", "version": "1.0.0", "request": "GetFeature",
                 "typeName": "ms:modis.ba.poly", "outputFormat": "geojson", "srsName": "EPSG:4326",
                 "bbox": ",".join(map(str, base["bounds"])) + ",EPSG:4326"}
        result = json.loads(fetch(EFFIS_SERVICE, query, timeout=35))
        if result.get("type") != "FeatureCollection":
            raise ValueError("EFFIS did not return a feature collection.")
        write_record(path, {"boundary": base["boundary"], "items": result["features"]})
        return result["features"], "current"
    except (OSError, RuntimeError, ValueError) as error:
        if failures is not None:
            failures["effis"] = str(error)[:200]
        saved = read_record(path)
        if saved.get("boundary") == base["boundary"]:
            return saved["items"], "cached"
        return [], "unavailable"


def download(url, target):
    if target.is_file():
        return target
    from urllib.request import Request, urlopen

    temporary = target.with_suffix(f".{uuid4().hex}.download")
    try:
        with urlopen(Request(url, headers={"User-Agent": "AlgarrobaMapViewer/16"}), timeout=55) as response:
            with temporary.open("wb") as file:
                shutil.copyfileobj(response, file, length=1024 * 1024)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def polygon(geometry):
    """Keep polygon components of a repaired geometry and discard zero-area contacts."""
    result = ogr.Geometry(ogr.wkbMultiPolygon)

    def visit(shape):
        kind = ogr.GT_Flatten(shape.GetGeometryType())
        if kind == ogr.wkbPolygon:
            if not shape.IsEmpty() and shape.GetArea() > 0:
                result.AddGeometry(shape)
        elif kind in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
            for part in shape:
                visit(part)

    if geometry and not geometry.IsEmpty():
        visit(geometry if geometry.IsValid() else geometry.MakeValid())
    return result


def feature(study, geometry, *, identity, name, start, end=None, mapped=None, available=None,
            source, url, status, precision, provider_area=None, related=None, end_source=None, source_id=None):
    if not geometry:
        return None
    geom_type = ogr.GT_Flatten(geometry.GetGeometryType())
    if geom_type == ogr.wkbPoint:
        location = transform_geometry(geometry, 4326, ANALYSIS_CRS)
        if not study.Intersects(location):
            return None
        shape, marker, hectares, full = geometry, geometry, None, None
    else:
        whole = polygon(transform_geometry(geometry, 4326, ANALYSIS_CRS))
        if whole.IsEmpty():
            return None
        clipped = polygon(study.Intersection(whole))
        if clipped.IsEmpty():
            return None
        full, hectares = round(whole.GetArea() / 10000, 2), round(clipped.GetArea() / 10000, 2)
        largest = max(clipped, key=lambda member: member.GetArea())
        shape = transform_geometry(clipped, ANALYSIS_CRS, 4326)
        marker = transform_geometry(largest.PointOnSurface(), ANALYSIS_CRS, 4326)
    exported = json.loads(shape.ExportToJson())
    properties = {"id": identity, "name": name, "start": start, "end": end, "mapped": mapped,
                  "visibleFrom": available or mapped or end or start, "source": source, "sourceUrl": url,
                  "status": status, "datePrecision": precision, "providerAreaHa": provider_area,
                  "mappedAreaHa": full, "studyAreaHa": hectares, "coordinates": [marker.GetX(), marker.GetY()],
                  "relatedSourceUrl": related, "endSourceUrl": end_source, "sourceRecordId": source_id}
    properties["eventRevision"] = signature([identity, start, end, properties["visibleFrom"], exported])
    return {"type": "Feature", "id": identity, "geometry": exported, "properties": properties,
            "sourceGeometry": json.loads(geometry.ExportToJson())}


def match_pilot(start, geometry):
    if not start or not geometry:
        return None
    west, east, south, north = geometry.GetEnvelope()
    if "2014-03-24" <= start <= "2014-03-29" and east > -2.63 and west < -2.52 and north > 36.88 and south < 36.96:
        return ALHAMA
    if "2019-07-12" <= start <= "2019-07-17" and east > -2.72 and west < -2.54 and north > 36.93 and south < 37.03:
        return TERQUE
    return None


def from_rediam(study, record, year):
    fields = record["fields"]
    shape = ogr.CreateGeometryFromJson(json.dumps(record["geometry"]))
    start = to_date(fields.get("fecha_inc") or fields.get("fecha") or fields.get("fecha_ini") or fields.get("fecha_inicio"))
    end = to_date(fields.get("fecha_fin") or fields.get("f_fin") or fields.get("fecha_ext"))
    name = (fields.get("nombre") or fields.get("municipio") or fields.get("municip") or fields.get("paraje") or "").strip()
    pilot = match_pilot(start, shape)
    if pilot == ALHAMA:
        name, start, end = "Alhama de Almería · Sierra de Gádor", "2014-03-25", "2014-03-30"
    elif pilot == TERQUE:
        name, start = "Terque · Sierra de Gádor", "2019-07-13"
    if not name or name.isdigit():
        name = f"Mapped wildfire · {start or year}"
    canonical = str(fields.get("codigo") or fields.get("id_incendio") or "").strip()
    total = number(fields.get("sup_total") or fields.get("superficie") or fields.get("sup_ha") or fields.get("area_ha"))
    if total is None:
        total = sum(number(fields.get(key)) or 0 for key in ("sup_arbola", "sup_matorr", "sup_pastiz")) or None
    return feature(study, shape, identity=pilot or f"rediam-{year}-{signature([canonical, record['geometry']])}",
                   name=name, start=start, end=end, available=end or start or f"{year}-12-31",
                   source="REDIAM · Junta de Andalucía", url=REDIAM, status="Official perimeter",
                   precision="day" if start else "year", provider_area=round(total, 2) if total else None,
                   related=PROVINCE_2014 if pilot == ALHAMA else None, end_source=ALHAMA_END if pilot == ALHAMA else None,
                   source_id=canonical or None)


def from_effis(study, record):
    fields = {key.casefold(): value for key, value in (record.get("properties") or {}).items()}
    start = to_date(fields.get("firedate"))
    if not start or start < "2008-01-01" or not record.get("geometry"):
        return None
    end = to_date(fields.get("finaldate"))
    shape = ogr.CreateGeometryFromJson(json.dumps(record["geometry"]))
    # The EFFIS WFS serializes EPSG:4326 coordinates in latitude/longitude order.
    shape.SwapXY()
    pilot = match_pilot(start, shape)
    title = "Terque · Sierra de Gádor" if pilot == TERQUE else fields.get("commune")
    identity = pilot or "effis-" + signature([record.get("id") or fields.get("id"), start, record["geometry"]])
    return feature(study, shape, identity=identity, name=title or f"Mapped wildfire · {start}",
                   start="2019-07-13" if pilot == TERQUE else start, end=end,
                   source="Copernicus EFFIS", url=EFFIS, status="Provisional satellite perimeter",
                   precision="day" if pilot == TERQUE else "satellite date", provider_area=number(fields.get("area_ha")),
                   source_id=str(fields["id"]) if fields.get("id") is not None else None)


def terque_feature(study, inputs):
    try:
        path = download(TERQUE_ZIP, inputs / "emsr370.zip")
        with ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".shp") and "observedeventa" in name.lower()]
        geometries = []
        for name in names:
            with ogr.Open(f"/vsizip/{path.as_posix()}/{name}") as dataset:
                layer = dataset.GetLayer()
                for row in layer:
                    shape = row.GetGeometryRef()
                    if shape and ogr.GT_Flatten(shape.GetGeometryType()) in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
                        source = int(layer.GetSpatialRef().GetAuthorityCode(None) or 4326)
                        geometries.append(polygon(transform_geometry(shape, source, ANALYSIS_CRS)))
        if not geometries:
            raise ValueError("No grading perimeter in the Copernicus vector package.")
        merged = ogr.Geometry(ogr.wkbMultiPolygon)
        for group in geometries:
            for part in group:
                merged.AddGeometry(part)
        shape = transform_geometry(merged.UnionCascaded(), ANALYSIS_CRS, 4326)
        return feature(study, shape, identity=TERQUE, name="Terque · Sierra de Gádor", start="2019-07-13",
                       mapped="2019-07-16", provider_area=1154.2, source="Copernicus EMS Rapid Mapping · EMSR370",
                       url=CEMS, status="Official mapped perimeter", precision="day", source_id="EMSR370_AOI01_GRA")
    except (OSError, RuntimeError, ValueError):
        log_message("The Copernicus EMSR370 grading perimeter could not be read.")
        return None


def alhama_fallback(study, inputs):
    """Use the verified date/location of JRC's coarse MODIS event when REDIAM is unavailable."""
    try:
        path = download(GLOBFIRE_DOWNLOAD, inputs / "globfire-2014.gpkg.gz")
        target = inputs / "globfire-2014.gpkg"
        if not target.is_file():
            temporary = target.with_suffix(".unpacking")
            try:
                with gzip.open(path, "rb") as source, temporary.open("wb") as output:
                    shutil.copyfileobj(source, output)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
        with ogr.Open(str(target)) as dataset:
            layer = dataset.GetLayer()
            layer.SetSpatialFilterRect(-2.66, 36.85, -2.49, 36.99)
            matching = []
            for row in layer:
                fields = {key.casefold(): value for key, value in row.items().items()}
                start = to_date(fields.get("initialdate") or fields.get("initial_date"))
                end = to_date(fields.get("finaldate") or fields.get("final_date"))
                shape = row.GetGeometryRef()
                if match_pilot(start, shape) == ALHAMA:
                    entry = feature(study, shape, identity=ALHAMA, name="Alhama de Almería · Sierra de Gádor",
                                    start="2014-03-25", end="2014-03-30", mapped=end, source="JRC GlobFire · MODIS 500 m",
                                    url=GLOBFIRE, related=PROVINCE_2014, status="Coarse satellite perimeter",
                                    precision="day", provider_area=3212.65, end_source=ALHAMA_END)
                    if entry:
                        matching.append(entry)
            return max(matching, key=lambda item: item["properties"]["studyAreaHa"], default=None)
    except (OSError, RuntimeError, ValueError):
        log_message("The JRC GlobFire archive could not be read.")
        return None


def point_records(study, path):
    """Optional locally supplied documented locations with a source and date precision."""
    for item in read_record(path).get("features", []):
        props = item.get("properties", {})
        geometry = item.get("geometry") or {}
        if (geometry.get("type") != "Point" or not props.get("name")
                or not props.get("source") or not str(props.get("sourceUrl")).startswith("https://")):
            continue
        raw = str(props.get("start") or "")
        start, available, precision = to_date(raw), None, "day"
        try:
            if len(raw) == 4:
                available, precision = date(int(raw), 12, 31).isoformat(), "year"
            elif len(raw) == 7:
                year, month = map(int, raw.split("-"))
                available, precision = date(year, month, monthrange(year, month)[1]).isoformat(), "month"
        except ValueError:
            continue
        if not (start or available):
            continue
        shape = ogr.CreateGeometryFromJson(json.dumps(geometry))
        entry = feature(study, shape, identity="reported-" + signature(item), name=props["name"], start=start,
                        end=to_date(props.get("end")), available=available, source=props["source"], url=props["sourceUrl"],
                        status="Reported location", precision=precision)
        if entry:
            yield entry


def same_event(left, right):
    a, b = left["properties"], right["properties"]
    if a["id"] == b["id"]:
        return True
    if not a["start"] or not b["start"]:
        return False
    if abs((date.fromisoformat(a["start"]) - date.fromisoformat(b["start"])).days) > 7:
        return False
    first = ogr.CreateGeometryFromJson(json.dumps(left["geometry"]))
    second = ogr.CreateGeometryFromJson(json.dumps(right["geometry"]))
    if left["geometry"]["type"] == "Point" or right["geometry"]["type"] == "Point":
        return first.Intersects(second)
    intersection = first.Intersection(second)
    return intersection is not None and intersection.GetArea() >= min(first.GetArea(), second.GetArea()) * .45


def build_catalog(root, base, progress, *, pilots_only=False):
    inputs = root / DIRECTORY / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    study = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(base["boundary"])), 4326, ANALYSIS_CRS)
    previous = read_record(root / CATALOG)
    if previous.get("boundary") != base["boundary"]:
        previous = {}
    years = (2014, 2019) if pilots_only else REDIAM_YEARS
    progress(stage="Checking wildfire perimeters", done=0, total=len(years) + 2)
    official, states = [], {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        rediam = [pool.submit(rediam_features, base, year, inputs) for year in years]
        effis = pool.submit(effis_features, base, inputs)
        terque = pool.submit(terque_feature, study.Clone(), inputs)
        for index, (year, result) in enumerate(zip(years, rediam, strict=True), 1):
            items, state = result.result()
            states[str(year)] = state
            official.extend(entry for item in items if (entry := from_rediam(study, item, year)))
            progress(stage="Checking REDIAM perimeters", done=index, total=len(years) + 2, detail=str(year))
        results, effis_state = effis.result()
        terque = terque.result()
    if terque:
        official = [terque, *(entry for entry in official if not same_event(terque, entry))]
    if not any(item["id"] == ALHAMA for item in official):
        fallback = alhama_fallback(study, inputs)
        if fallback:
            official.append(fallback)
    provisional = [entry for item in results if (entry := from_effis(study, item))]
    features = official[:]
    for entry in [*provisional, *point_records(study, inputs / "reported-locations.geojson"), *previous.get("features", [])]:
        if not any(same_event(entry, known) for known in features):
            features.append(entry)
    features.sort(key=lambda item: (item["properties"]["visibleFrom"], item["id"]))
    coverage = {"rediamYears": {**previous.get("coverage", {}).get("rediamYears", {}), **states},
                "effis": effis_state, "rediamMinimumHa": 10}
    payload = {"type": "FeatureCollection", "boundary": base["boundary"], "features": features, "coverage": coverage}
    payload["revision"] = signature(payload)
    if features or not previous:
        write_record(root / CATALOG, payload)
    log_message(f"Prepared {len(features)} wildfire footprints or documented locations within Andarax.")
    return payload
