"""Independent, resumable mainland products shared across municipal selections."""
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
import threading

from archive import (ArchiveWriter, preparation_active, preparation_lock, PreparationBusy,
                     read_manifest, read_record, readonly, write_record)

# Conservative peak estimates in decimal GB. Always leave the import reserve intact.
PRODUCTS = {
    "terrain": ("Elevation, shaded relief, slope and aspect", 2, ["elevation","hillshade","slope","aspect"]),
    "soils": ("Regional soils", 3, ["soils"]),
    "land": ("Six land-cover surveys and orchard context", 6, ["land-cover","eco-orchards"]),
    "rivers": ("Watercourses", 2, ["watercourses"]),
    "historic": ("Aerial photographs · 1956–57", 4, ["al20-ams-series-b"]),
    "aerial": ("Current aerial mosaic", 4, ["al20-pnoa-current"]),
    "pti": ("PTI-grid · rainfall and temperatures", 3, ["pti-rain","pti-tmin","pti-tmax"]),
    "era5": ("ERA5-Land · rainfall and temperatures", 1, ["era5-land-rain","era5-land-tmin","era5-land-tmax"]),
}
FOLDER = Path("regional/base")
LOCK = FOLDER / "preparation"
_guard = threading.Lock()
_running = set()


def file_for(product):
    if not isinstance(product, str) or product not in PRODUCTS:
        raise ValueError("Choose a regional map product.")
    return "andarax.regional-" + product + ".sqlite"


def product_for(asset):
    if isinstance(asset, str) and asset.startswith("base-"):
        product = asset.split("-", 2)[1]
        if product in PRODUCTS:
            return product
    return None


def source_for(root, asset):
    return root / file_for(product_for(asset))


def _version(path):
    from eco_pixels import _stamp
    return (path, *_stamp(path))


@lru_cache(maxsize=12)
def _published(stamp):
    return read_manifest(stamp[0])


def _catalog(root):
    from regional_runtime import APPROVED
    for product in PRODUCTS:
        path = root / file_for(product)
        if path.is_file():
            try:
                entry = _published(_version(path))
                if (sorted(entry.get("municipalities", [])) == sorted(APPROVED)
                        and entry.get("revision")
                        and sorted(row["id"] for row in entry["layers"]) == sorted(PRODUCTS[product][2])
                        and all(row["frames"] and all(product_for(f["asset"]) == product for f in row["frames"])
                                for row in entry["layers"])):
                    yield product, entry
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                continue  # Keep the original layer available after an interrupted release.


def attach(root, manifest):
    import copy
    from regional_runtime import selection_key
    ids = manifest["regional"].get("ids") or _selected(root)
    layers = {l["id"]: l for l in manifest["layers"]}
    versions = []
    for product, entry in _catalog(root):
        versions.append(entry["revision"])
        for layer in entry["layers"]:
            enriched = copy.deepcopy(layer)
            enriched.update(regionalBase=product, regionalRevision=entry["revision"])
            for frame in enriched["frames"]:
                frame["regionalRevision"] = "mb-" + selection_key(ids) + "-" + entry["revision"]
            layers[layer["id"]] = enriched
    if versions:
        manifest["revision"] = hashlib.sha256(repr([manifest["revision"], versions]).encode()).hexdigest()[:24]
        manifest["layers"] = list(layers.values())
    manifest["regional"]["baseProducts"] = {
        key: dict(title=title, workingGB=gb, layers=ids) for key,(title,gb,ids) in PRODUCTS.items()
    }


def _selected(root, revision=None):
    from regional_runtime import active, APPROVED, decode
    # Keep the immutable tile URI and probe tied to this tab's original outline.
    if isinstance(revision, str) and revision.startswith("mb-"):
        ids = decode(revision.split("-", 2)[1])
    else:
        ids = active(root)
    return tuple(i for i in ids if i in APPROVED)


def location(root, body):
    from eco_pixels import _stamp
    from regional_pixels import _town
    from regional_runtime import selection_key
    point = body["lon"], body["lat"]
    if not all(type(v) in (float, int) for v in point) or not -5 < point[0] < -1 or not 36.5 < point[1] < 39:
        return None
    path = root / "regional/municipalities.geojson"
    ids = _selected(root, body.get("regionalRevision"))
    return ids if ids and _town(path, _stamp(path), selection_key(ids), point) else None


@lru_cache(maxsize=2)
def _world(stamp):
    from regional_rain import world_polygons
    data = read_record(stamp[0])
    def parts(geometry):
        return [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    return world_polygons({f["properties"]["id"]: parts(f["geometry"]) for f in data["features"]})


@lru_cache(maxsize=160)
def _mask(stamp, ids, z, x, y):
    from regional_rain import world_mask
    return world_mask(_world(stamp), ids, z, x, y)


def tile(root, asset, z, x, y, revision=None):
    from PIL import Image, ImageChops
    from regional_runtime import APPROVED
    path = source_for(root, asset)
    if not path.is_file():
        raise ValueError("Reload the archive to see available regional layers.")
    ids = _selected(root, revision)
    if not ids:
        return None
    if product_for(asset) in ("pti","era5"):
        from regional_base_weather import tile as weather_tile
        data = weather_tile(root, asset, z, x, y, list(ids))
        return ("image/png", data) if data else None
    else:
        with closing(readonly(path)) as db:
            row = db.execute("SELECT mime,data FROM tiles WHERE asset=? AND z=? AND x=? AND y=?",
                             (asset,z,x,y)).fetchone()
        if not row:
            return None
        mime, data = row
    if not data:
        return None
    if set(ids) == set(APPROVED):
        return mime, data
    mask = _mask(_version(root / "regional/municipalities.geojson"), ids, z,x,y)
    if mask.getbbox() is None:
        return None
    image = Image.open(io.BytesIO(data)).convert("RGBA")
    image.putalpha(ImageChops.multiply(mask, image.getchannel("A")))
    buf = io.BytesIO()
    image.save(buf, "PNG", compress_level=2)
    return "image/png", buf.getvalue()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def status(root):
    record = read_record(root / FOLDER / "status.json")
    with _guard:
        running = root in _running or preparation_active(root / LOCK)
    if not running and record.get("state") == "running":
        record.update(state="paused", message="Preparation stopped. Resume to reuse completed maps.")
    record["busy"] = running
    record["queue"] = read_record(root / FOLDER / "queue.json")
    record["published"] = {p: dict(revision=m["revision"], updated=m.get("preparedAt"),
                                    layers=[l["id"] for l in m["layers"]]) for p,m in _catalog(root)}
    record["free"] = shutil.disk_usage(root).free
    return record


def _space(root, product):
    from regional_jobs import space
    amount = PRODUCTS[product][1] * 1_000_000_000
    info = space(root, amount)
    if info["blocked"]:
        raise ValueError(info["blocked"])


def start(root, body):
    from eco_api import worker
    product = body.get("product")
    if product == "missing":
        saved = dict(_catalog(root))
        jobs = [key for key in PRODUCTS if key not in saved]
        if not jobs:
            raise ValueError("The mainland products are already available.")
    else:
        file_for(product)
        jobs = [product]
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    with _guard:
        if root in _running or preparation_active(root / LOCK):
            raise ValueError("A mainland product is already being prepared.")
        _space(root, jobs[0])
        _running.add(root)

    def launch():
        try:
            with preparation_lock(root / LOCK):
                queue = dict(jobs=jobs, done=[], errors={})
                for key in jobs:
                    write_record(folder / "queue.json", queue)
                    write_record(folder / "status.json", dict(product=key, state="running",
                                 updated=_now(), message="Checking available maps"))
                    try:
                        _space(root, key)
                        result = worker(root, "regional-base", dict(product=key))
                        queue["done"].append(key)
                        write_record(folder / "status.json", dict(result, state="complete", updated=_now()))
                    except Exception as error:
                        message = str(error)[:250]
                        queue["errors"][key] = message
                        write_record(folder / "status.json", dict(product=key, state="failed",
                                     updated=_now(), message=message))
                    write_record(folder / "queue.json", queue)
        except PreparationBusy:
            pass
        finally:
            with _guard:
                _running.discard(root)
    threading.Thread(target=launch, daemon=True).start()
    return status(root)


def region_for(root):
    from geodata import ANALYSIS_CRS, geometry_bounds, normalized_bounds, transform_geometry
    from mtn25_region import plan
    area, codes, _, _ = plan(root)
    boundary = transform_geometry(area, ANALYSIS_CRS, 4326)
    return dict(ids=codes, cutline=area, boundary=json.loads(boundary.ExportToJson()),
                utm=normalized_bounds(geometry_bounds(area), 20), bounds=list(geometry_bounds(boundary)))


def _town_grid(root, dataset, codes):
    from osgeo import gdal, ogr
    from geodata import transform_geometry
    shapes = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = shapes.CreateLayer("towns", dataset.GetSpatialRef())
    layer.CreateField(ogr.FieldDefn("town", ogr.OFTInteger))
    for item in read_record(root / "regional/municipalities.geojson")["features"]:
        code = item["properties"]["id"]
        if code not in codes:
            continue
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetField("town", codes.index(code) + 1)
        geom = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
        feature.SetGeometry(transform_geometry(geom, 4326, int(dataset.GetSpatialRef().GetAuthorityCode(None))))
        layer.CreateFeature(feature)
    target = gdal.GetDriverByName("MEM").Create("", dataset.RasterXSize, dataset.RasterYSize, 1, gdal.GDT_Byte)
    target.SetGeoTransform(dataset.GetGeoTransform())
    target.SetProjection(dataset.GetProjection())
    gdal.RasterizeLayer(target, [1], layer, options=["ATTRIBUTE=town"])
    return target.ReadAsArray()


def validate(writer, layers, region, stage):
    import numpy as np
    from osgeo import gdal
    root = writer.target.parent
    codes = region["ids"]
    grids, result = {}, {}
    for index, layer in enumerate(layers):
        stage("Checking municipal coverage · " + layer["title"], index, len(layers))
        checks = result[layer["id"]] = {}
        if layer.get("weatherDays"):
            checks["weather"] = layer["weatherDays"]
            continue
        for frame in layer["frames"]:
            record = checks[frame["asset"]] = {}
            ref = frame.get("values") or layer.get("values")
            if not ref:
                raise ValueError(f"{layer['title']} has no analysis file.")
            path = (root / ref["path"]).resolve()
            if not path.is_relative_to(root / "values") or not path.is_file():
                raise ValueError(f"Missing local analysis file for {layer['title']}.")
            tile = writer.db.execute("SELECT length(data) FROM tiles WHERE asset=? LIMIT 1", (frame["asset"],)).fetchone()
            if not tile or not tile[0]:
                raise ValueError(f"Missing display tiles for {layer['title']}.")
            if path.suffix == ".gpkg":
                with closing(readonly(path)) as db:
                    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise ValueError("Damaged regional survey. Prepare this map again.")
                record.update(features=ref.get("featureCount"), coverage=frame.get("coverage"))
                record.update(frame.get("municipalCoverage", {}))
                continue
            with gdal.Open(str(path)) as ds:
                key = (ds.RasterXSize, ds.RasterYSize, ds.GetGeoTransform(), ds.GetProjection())
                if key not in grids:
                    grids[key] = _town_grid(root, ds, codes)
                towns = grids[key]
                band = ds.GetRasterBand(4 if ds.RasterCount == 4 else 1)
                nodata = band.GetNoDataValue()
                totals = np.zeros(len(codes)+1, dtype="int64")
                counts = totals.copy()
                for y in range(0, ds.RasterYSize, 256):
                    ids = towns[y:y+256]
                    data = band.ReadAsArray(0, y, ds.RasterXSize, len(ids))
                    valid = data > 0 if ds.RasterCount == 4 else np.isfinite(data)
                    if nodata is not None:
                        valid &= data != nodata
                    totals += np.bincount(ids.ravel(), minlength=len(totals))
                    counts += np.bincount(ids[valid], minlength=len(counts))
                record.update({code: dict(cells=int(totals[i]), valid=int(counts[i]))
                               for i,code in enumerate(codes,1)})
                frame["municipalCoverage"] = record
    return result


def execute(root, product):
    from regional_jobs import RESERVE
    path = root / file_for(product)
    if product in ("terrain", "aerial", "historic"):
        from regional_base_raster import pack
    elif product in ("pti", "era5"):
        from regional_base_weather import pack
    else:
        from regional_base_vector import pack

    def stage(message, done=0, total=0):
        if shutil.disk_usage(root).free < RESERVE:
            raise ValueError("Less than 50 GB free. Free space and resume.")
        write_record(root / FOLDER / "status.json", dict(product=product, state="running",
            message=message, done=int(done), total=int(total), updated=_now()))

    stage("Reading the approved mainland boundary")
    region = region_for(root)
    with ArchiveWriter(path, resume=True, append=path.is_file() and product not in ("pti","era5")) as writer:
        layers = pack(writer, region, product, stage)
        if {l["id"] for l in layers} != set(PRODUCTS[product][2]):
            raise ValueError("The regional preparation did not return every requested layer.")
        for layer in layers:
            if not layer["frames"] or any(product_for(f["asset"]) != product for f in layer["frames"]):
                raise ValueError("Missing or invalid regional frame.")
        digest = hashlib.sha256(json.dumps(layers, sort_keys=True).encode()).hexdigest()[:20]
        stage("Checking saved tiles and source files")
        report = validate(writer, layers, region, stage)
        writer.publish(dict(title=PRODUCTS[product][0], preparedAt=_now(), layers=layers,
            base=layers[0]["id"], municipalities=region["ids"], boundary=region["boundary"],
            bounds=region["bounds"], start="", end="", coverage=[], revision=digest))
    write_record(root / FOLDER / (product + "-coverage.json"), dict(revision=digest, layers=report))
    noun = "layer" if len(layers) == 1 else "layers"
    return dict(product=product, revision=digest, message=f"Published {len(layers)} {noun} for {len(region['ids'])} municipalities.")
