"""Download selected AL20 source windows and prepare a versioned offline archive."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
import json
from pathlib import Path
import shutil
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr
from PIL import Image

from alhama import GROUP_BASE, GROUP_VEGETATION, GROUP_WATER, frame, geojson, layer
from archive import ArchiveWriter, read_manifest
from import_products import satellite_checkpoint_keys
from satellite_import import AL20_HOLD, weeks
from satellite_progress import SatelliteProgress, log_message
import provider_status as providers
from geodata import (
    ANALYSIS_CRS, NDMI, NDVI, NODATA, crs, cutline_mask, geometry_bounds, keep_values, lonlat_bounds,
    make_raster, normalized_bounds, pack_raster, ramp_legend, raster_painter, reflectance_values, temporary_file,
    transform_geometry, encode_display_tiles,
)

IGN_FEATURES = "https://api-features.ign.es/collections/administrativeunit/items"
IGN_TOPO = "https://www.ign.es/wms-inspire/mapa-raster"
AL20_SOURCE = "https://www.juntadeandalucia.es/organismos/agriculturapescaaguaydesarrollorural/areas/desarrollo-rural/grupos-desarrollo-rural/paginas/gdr-almeria-sierranevada-2023-2027.html"
STAC = "https://earth-search.aws.element84.com/v1/search"
COLLECTIONS = ("sentinel-2-c1-l2a", "sentinel-2-l2a")
MUNICIPALITIES = (
    "Abla", "Abrucena", "Alboloduy", "Alcolea", "Alhabia", "Alhama de Almería", "Alicún", "Almócita",
    "Alsodux", "Bayárcal", "Beires", "Bentarique", "Berja", "Canjáyar", "Dalías", "Enix", "Felix", "Fiñana",
    "Fondón", "Huécija", "Íllar", "Instinción", "Las Tres Villas", "Laujar de Andarax", "Nacimiento", "Ohanes",
    "Padules", "Paterna del Río", "Rágol", "Santa Cruz de Marchena", "Santa Fe de Mondújar", "Terque",
)
BANDS_10 = ("red", "green", "blue", "nir")
BANDS_20 = ("nir08", "swir16")


def fetch(url, params=None, *, body=None, headers=None, timeout=55):
    if params:
        url += "?" + urlencode(params, doseq=True)
    request_headers = {"User-Agent": "Algarroba-map-viewer/0.1", **(headers or {})}
    data = None
    if body is not None:
        request_headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    for attempt in range(3):
        try:
            with urlopen(Request(url, data=data, headers=request_headers), timeout=timeout) as response:
                return response.read()
        except HTTPError as error:
            if error.code == 429 and providers.enabled():
                # Let the regional monitor honor Retry-After before any further request.
                raise
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            time.sleep(2**attempt)
        except (URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
            if attempt == 2:
                if isinstance(error, IncompleteRead):
                    raise ConnectionError(f"The source sent an incomplete response. {url}") from error
                raise
            time.sleep(2**attempt)


def municipalities():
    catalog = json.loads(fetch(IGN_FEATURES, {
        "f": "json", "limit": 100, "bbox": "-3.15,36.57,-2.35,37.31",
        "nationallevelname": "Municipio", "skipGeometry": "true", "properties": "nationalcode,nameunit,codnut3",
    }))
    candidates = {item["properties"]["nameunit"].casefold(): item["id"] for item in catalog["features"]
                  if item["properties"]["codnut3"] == "ES611"}
    expected = {name.casefold() for name in MUNICIPALITIES}
    if expected - candidates.keys():
        raise ValueError(f"IGN municipality catalog is missing: {sorted(expected - candidates.keys())}.")

    def feature(name):
        return json.loads(fetch(f"{IGN_FEATURES}/{candidates[name.casefold()]}", {"f": "json"}))

    with ThreadPoolExecutor(max_workers=4) as executor:
        return list(executor.map(feature, MUNICIPALITIES))


def region_boundary(data_dir):
    path = data_dir / "sources" / "al20-municipalities.geojson"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        features = json.loads(path.read_text(encoding="utf-8"))["features"]
    else:
        print("Downloading the 32 AL20 municipal polygons from IGN", flush=True)
        features = municipalities()
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8")
        pending.replace(path)
    if {item["properties"]["nameunit"].casefold() for item in features} != {name.casefold() for name in MUNICIPALITIES}:
        raise ValueError(f"Municipal membership in {path} differs from AL20.")
    collection = ogr.Geometry(ogr.wkbMultiPolygon)
    for feature in features:
        source = ogr.CreateGeometryFromJson(json.dumps(feature["geometry"]))
        projected = transform_geometry(source, 4326, ANALYSIS_CRS)
        if not projected.IsValid():
            projected = projected.MakeValid()
        if projected.GetGeometryName() == "POLYGON":
            collection.AddGeometry(projected)
        elif projected.GetGeometryName() == "MULTIPOLYGON":
            for geometry in projected:
                collection.AddGeometry(geometry)
        else:
            raise ValueError(f"Unsupported municipal geometry for {feature['properties']['nameunit']}.")
    cutline = collection.UnionCascaded()
    if cutline.IsEmpty() or not cutline.IsValid():
        raise ValueError("The AL20 municipal union is invalid.")
    print(f"AL20 cutline covers {cutline.GetArea() / 1e6:,.0f} km²", flush=True)
    # The source file and the actual raster mask retain exact geometry. The map outline is simplified.
    return cutline, path.relative_to(data_dir).as_posix()


def region_topography(writer, region, *, asset="al20-topo", context=False, cell=20, max_zoom=13):
    cached = writer.asset(asset)
    if cached:
        return cached
    bounds = normalized_bounds(region["utm"], cell)
    width = round((bounds[2] - bounds[0]) / cell)
    height = round((bounds[3] - bounds[1]) / cell)
    # Request a bounded number of square extracts to comply with WMS image-size limits.
    backdrop = np.zeros((3, height, width), dtype=np.uint8)
    block = 1536
    def extract(offset):
        row, col = offset
        w, h = min(block, width - col), min(block, height - row)
        west, north = bounds[0] + col * cell, bounds[3] - row * cell
        request = {
            "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetMap", "LAYERS": "mtn_rasterizado",
            "STYLES": "", "SRS": "EPSG:25830", "BBOX": f"{west},{north-h*cell},{west+w*cell},{north}",
            "WIDTH": w, "HEIGHT": h, "FORMAT": "image/png",
        }
        with Image.open(BytesIO(fetch(IGN_TOPO, request))) as image:
            if image.size != (w, h):
                raise ValueError("IGN returned an unexpected topographic map size.")
            pixels = np.asarray(image.convert("RGB")).transpose(2, 0, 1)
        return row, col, pixels

    offsets = [(row, col) for row in range(0, height, block) for col in range(0, width, block)]
    with ThreadPoolExecutor(max_workers=4) as executor:
        for index, (row, col, pixels) in enumerate(executor.map(extract, offsets), 1):
            _, h, w = pixels.shape
            backdrop[:, row:row+h, col:col+w] = pixels
            if len(offsets) > 10 and (index == len(offsets) or index % 8 == 0):
                log_message(f"Read {index:,} of {len(offsets):,} IGN map extracts.")
    pixels = backdrop
    if not context:
        mask = cutline_mask(region["cutline"], bounds, width, height)
        pixels = np.concatenate((backdrop, (mask * 255).astype(np.uint8)[None]))
    dataset = make_raster(bounds, pixels, nodata=None)
    if not context:
        dataset.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
    return pack_raster(writer, asset, dataset, frame(), region["bounds"], max_zoom, rgb=True, retain=False)


def prioritize_years(windows, frames, requested):
    by_year = {}
    for window in windows:
        by_year.setdefault(window[1].year, []).append(window)
    attempted = set()
    for year, yearly_windows in by_year.items():
        # Start near the same point in the season for each year.
        anchor = date(year, 6, 8)
        ordered = sorted(yearly_windows, key=lambda window: abs(window[1] - anchor))
        for window in ordered:
            if all(any(captured.startswith(str(year) + "-") for captured in frames[layer_id]) for layer_id in requested):
                break
            attempted.add(window)
            yield window, True
    for window in windows:
        if window not in attempted:
            yield window, False


def clipped_bbox(bounds):
    return ",".join(f"{coordinate:.8f}" for coordinate in bounds)


def stac_items(bounds, first, last):
    query = {
        "collections": ",".join(COLLECTIONS), "bbox": clipped_bbox(bounds), "limit": 100,
        "datetime": f"{first}T00:00:00Z/{last}T23:59:59Z",
    }
    page = json.loads(fetch(STAC, query))
    visited = set()
    while True:
        yield from page["features"]
        following = next((link for link in page["links"] if link["rel"] == "next"), None)
        if following is None:
            return
        url = following["href"]
        if url in visited or not url.startswith("https://earth-search.aws.element84.com/"):
            raise ValueError("Unexpected pagination link from Earth Search.")
        visited.add(url)
        page = json.loads(fetch(url, body=following.get("body") if following.get("method") == "POST" else None))


def candidates(bounds, first, last, requested):
    if providers.enabled() and tuple(requested) in (("ndvi",), ("ndmi",)):
        from sentinel_fallback import monthly_candidates
        return monthly_candidates(bounds, first, last, requested)
    return group_candidates(stac_items(bounds, first, last), requested, first, last)


def group_candidates(items, requested, first, last):
    wanted = {"scl"}
    if "rgb" in requested:
        wanted.update(BANDS_10)
    if "ndvi" in requested:
        wanted.update(("red", "nir"))
    if "ndmi" in requested:
        wanted.update(BANDS_20)
    unique = {}
    seen = 0
    for item in items:
        seen += 1
        props = item["properties"]
        stamp = props["datetime"]
        tile = props.get("grid:code")
        if not tile:
            tile = "MGRS-" + "".join(str(props.get(key, "")) for key in ("mgrs:utm_zone", "mgrs:latitude_band", "mgrs:grid_square"))
        if tile == "MGRS-":
            raise ValueError(f"No MGRS grid identifier for {item['id']}.")
        if any(key not in item["assets"] or not item["assets"][key]["href"].lower().endswith((".tif", ".tiff")) for key in wanted):
            continue
        key = (stamp[:10], str(props.get("platform")), tile, props.get("sat:relative_orbit"))
        current = unique.get(key)
        # For duplicate products use the reprocessed Collection 1 COGs, then the newest processing record.
        priority = (item["collection"] == COLLECTIONS[0], props.get("created") or "", item["id"])
        if current is None or priority > current[0]:
            unique[key] = (priority, item)
    if seen and not unique:
        raise ValueError(f"Earth Search has scenes for {first} to {last} but returned no complete COG band set.")
    grouped = {}
    for key, (_, item) in sorted(unique.items(), key=lambda entry: (entry[0][0], entry[1][1]["id"])):
        grouped.setdefault(key[0], []).append(item)
    return grouped


@lru_cache(maxsize=24)
def scene_classification(url, receive=None):
    data = fetch(url, timeout=40)
    if receive:
        receive(len(data))
    return data


def read_asset(item, name, grid, receive=None):
    if providers.enabled() and name in ("red", "nir", "scl", *BANDS_20):
        from sentinel_fallback import monthly_band
        return monthly_band(item, name, grid)
    return _read_asset(item, name, grid, receive)


def _read_asset(item, name, grid, receive=None, *, ranges_only=False):
    asset = item["assets"][name]
    href = asset["href"]
    if href.startswith("s3://"):
        bucket, key = href[5:].split("/", 1)
        href = f"https://{bucket}.s3.amazonaws.com/{key}"
    if not href.startswith("https://"):
        raise ValueError(f"{item['id']} has a non-HTTPS asset for {name}.")
    def read(path):
        dataset = gdal.Open(str(path))
        return gdal.Warp(
            "", dataset, format="MEM", dstSRS="EPSG:25830", outputBounds=grid["bounds"],
            width=grid["width"], height=grid["height"], dstNodata=0, resampleAlg="near",
            warpMemoryLimit=128,
        ).ReadAsArray()

    if name == "scl" and not ranges_only:
        remote = scene_classification(href, receive)
        path = "/vsimem/scl-" + uuid4().hex + ".tif"
        gdal.FileFromMemBuffer(path, remote)
        try:
            return read(path)
        finally:
            gdal.Unlink(path)

    try:
        raw = read("/vsicurl/" + href)
    except RuntimeError as error:
        if ranges_only or ("IReadBlock" not in str(error) and "TIFFReadEncoded" not in str(error)):
            raise
        log_message(f"Range transfer failed for {item['id']} {name}. Retrying from a verified local copy.")
        with temporary_file(".tif") as path:
            request = Request(href, headers={"User-Agent": "Algarroba-map-viewer/0.1"})
            with urlopen(request, timeout=60) as response, path.open("wb") as local:
                expected = response.headers.get("Content-Length")
                if response.status != 200:
                    raise ValueError(f"Expected a complete source file for {item['id']} {name}.")
                while chunk := response.read(1024**2):
                    local.write(chunk)
                    if receive:
                        receive(len(chunk))
            if expected and path.stat().st_size != int(expected):
                raise ValueError(f"Source download for {item['id']} {name} was incomplete.")
            raw = read(path)
    if name == "scl":
        return raw
    meta = asset.get("raster:bands", [{}])[0]
    scale = meta.get("scale")
    offset = meta.get("offset")
    if scale is None:
        raise ValueError(f"{item['id']} {name} has no verified reflectance scale.")
    if item["properties"].get("earthsearch:boa_offset_applied") is True:
        offset = 0
    if offset is None:
        raise ValueError(f"{item['id']} {name} has no verified reflectance offset.")
    values = raw.astype(np.float32) * scale + offset
    values[raw == 0] = NODATA
    return values


def grid_for(region, cell):
    bounds = normalized_bounds(region["utm"], cell)
    width = round((bounds[2] - bounds[0]) / cell)
    height = round((bounds[3] - bounds[1]) / cell)
    return {"bounds": bounds, "width": width, "height": height,
            "mask": cutline_mask(region["cutline"], bounds, width, height)}


def coverage_score(items, grid, receive=None):
    combined = np.zeros_like(grid["mask"])
    for item in items:
        classification = read_asset(item, "scl", grid, receive)
        combined |= np.isin(classification, (4, 5, 6))
    return np.count_nonzero(combined & grid["mask"]) / np.count_nonzero(grid["mask"])


def select_scene(bounds, window, grid, requested, *, latest=False, receive=None):
    first, last = window
    day_items = candidates(bounds, first, last, requested)
    best = None
    if not day_items:
        return None
    with ThreadPoolExecutor(max_workers=min(4, len(day_items))) as executor:
        scores = executor.map(lambda items: coverage_score(items, grid, receive), day_items.values())
        for (captured, items), score in zip(day_items.items(), scores):
            if score < .5:
                continue
            ranking = (captured, score) if latest else (score, captured)
            if best is None or ranking > best[0]:
                best = (ranking, captured, score, items)
    return best


def mosaic(items, names, grid, progress, *, clear_union=None):
    values = np.full((len(names), grid["height"], grid["width"]), NODATA, dtype=np.float32)
    filled = np.zeros_like(grid["mask"])
    for index, item in enumerate(items, start=1):
        valid = np.isin(read_asset(item, "scl", grid, progress.bytes_received), (4, 5, 6)) & grid["mask"]
        if clear_union is not None:
            # Selection coverage counts clear pixels even when a spectral
            # band is missing or the final normalized difference is invalid.
            clear_union |= valid
        valid &= ~filled
        if not valid.any():
            progress.bands_skipped(len(names))
            continue

        def read_band(name):
            band = read_asset(item, name, grid, progress.bytes_received)
            progress.band_read()
            return band

        with ThreadPoolExecutor(max_workers=min(4, len(names))) as executor:
            bands = list(executor.map(read_band, names))
        valid &= np.logical_and.reduce([band != NODATA for band in bands])
        for i, band in enumerate(bands):
            values[i][valid] = band[valid]
        filled |= valid
        # A complete regional moisture crop already has both bands at every
        # in-bounds pixel. Later scenes cannot add values or clear coverage.
        if (clear_union is not None and names == BANDS_20 and index < len(items)
                and np.array_equal(filled, grid["mask"])):
            progress.bands_skipped((len(items) - index) * len(names))
            break
    return values, filled


def normalized_difference(a, b, valid):
    output = np.full(a.shape, NODATA, dtype=np.float32)
    np.divide(a - b, a + b, where=valid & ((a + b) > 0), out=output)
    ok = output != NODATA
    output[ok] = np.clip(output[ok], -1, 1)
    return output


def scene_assets(writer, captured, score, items, grids, region, requested, progress, *, allow_empty_ndmi=False):
    item_ids = [item["id"] for item in items]
    suffix = sha256(("v2:" + ",".join(item_ids)).encode()).hexdigest()[:14]
    ids = {key: key + "-" + captured + "-" + suffix for key in requested}
    known = {key: writer.asset(asset) for key, asset in ids.items()}
    if all(known.values()):
        progress.stage(f"Reused prepared maps for {captured}")
        return known
    capture = frame(
        captured, captured, sourceIds=item_ids,
        acquisitionTimestamps=[item["properties"]["datetime"] for item in items],
        sourceUrl=f"https://earth-search.aws.element84.com/v1/collections/{items[0]['collection']}/items/{item_ids[0]}",
    )

    if score is not None:
        capture["selectionCoverage"] = round(score * 100, 2)

    def with_coverage(grid, valid):
        return {**capture, "coverage": round(100 * np.count_nonzero(valid) / np.count_nonzero(grid["mask"]), 2)}
    need_ndvi = "ndvi" in known and not known["ndvi"]
    need_rgb = "rgb" in known and not known["rgb"]
    need_ndmi = "ndmi" in known and not known["ndmi"]
    names = BANDS_10 if need_rgb else ("red", "nir") if need_ndvi else ()
    progress.capture(captured, len(items) * (len(names) + (len(BANDS_20) if need_ndmi else 0)))
    if names:
        grid = grids[10]
        progress.stage("Reading 10 m satellite bands", receiving=True)
        values, mask = mosaic(items, names, grid, progress)
        if need_ndvi:
            progress.stage("Rendering greenness")
            ndvi = normalized_difference(values[names.index("nir")], values[0], mask)
            raw = make_raster(grid["bounds"], ndvi, names=["NDVI"], units=["dimensionless"])
            known["ndvi"] = pack_raster(writer, ids["ndvi"], raw, with_coverage(grid, ndvi != NODATA), region["bounds"], 14, palette=NDVI)
        if need_rgb:
            progress.stage("Rendering natural colour")
            raw = reflectance_values(grid["bounds"], values, list(BANDS_10))
            values_spec = keep_values(writer.target, ids["rgb"], raw)
            render = np.clip(values[:3], 0, .30) / .30
            rgb = (np.sqrt(render) * 255).astype(np.uint8)
            rgba = np.concatenate((rgb, (mask * 255).astype(np.uint8)[None]))
            display = make_raster(grid["bounds"], rgba, nodata=None)
            display.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
            known["rgb"] = encode_display_tiles(writer, ids["rgb"], {**with_coverage(grid, mask), "values": values_spec},
                                                region["bounds"], 14, raster_painter(display, None, rgb=True), imagery=True)
    if need_ndmi:
        grid = grids[20]
        progress.stage("Reading 20 m satellite bands", receiving=True)
        clear_union = np.zeros_like(grid["mask"]) if score is None else None
        values, mask = mosaic(items, BANDS_20, grid, progress, clear_union=clear_union)
        if clear_union is not None:
            score = np.count_nonzero(clear_union) / np.count_nonzero(grid["mask"])
            capture["selectionCoverage"] = round(score * 100, 2)
            if not score and allow_empty_ndmi:
                return known
        progress.stage("Rendering vegetation moisture")
        ndmi = normalized_difference(values[0], values[1], mask)
        if allow_empty_ndmi and not (ndmi != NODATA).any():
            return known
        raw = make_raster(grid["bounds"], ndmi, names=["NDMI"], units=["dimensionless"])
        known["ndmi"] = pack_raster(writer, ids["ndmi"], raw, with_coverage(grid, ndmi != NODATA), region["bounds"], 13, palette=NDMI)
    progress.stage(f"Prepared capture {captured}")
    return known


def merge_ranges(ranges):
    merged = []
    for first, last in sorted(ranges):
        if merged and date.fromisoformat(first) <= date.fromisoformat(merged[-1][1]) + timedelta(days=1):
            merged[-1][1] = max(last, merged[-1][1])
        else:
            merged.append([first, last])
    return merged


def satellite_layers(frames, ranges):
    layers = []
    for key, title, group, resolution, palette, note in (
        ("rgb", "Satellite · Natural colour", GROUP_VEGETATION, "10 m", None,
         "Sentinel-2 surface reflectance with a fixed stretch and cloud masking."),
        ("ndvi", "Greenness · NDVI", GROUP_VEGETATION, "10 m", NDVI,
         "Normalized difference of near-infrared and red reflectance. Selected regionally clear observations."),
        ("ndmi", "Vegetation moisture · NDMI", GROUP_WATER, "20 m", NDMI,
         "Near- and shortwave-infrared contrast. A vegetation moisture indicator."),
    ):
        if frames[key]:
            layers.append(layer(key, title, group, "satellite", sorted(frames[key].values(), key=lambda item: item["captured"]),
                                "Copernicus Sentinel‑2 via Earth Search", STAC, resolution=resolution,
                                legend=ramp_legend(palette) if palette else [], note=note, coverage=ranges[key]))
    return layers


def regional_manifest(reference_layers, frames, ranges, region, boundary, boundary_path, through, issues):
    coverage = merge_ranges([window for entries in ranges.values() for window in entries])
    complete = all(len(entries) == 1 and entries[0] == ["2017-01-01", through] for entries in ranges.values())
    subtitle = "satellite catalog from 2017" if complete else "partially prepared satellite archive" if coverage else "regional reference map"
    return {
        "title": "Alpujarra–Sierra Nevada Almeriense", "subtitle": "AL20 · 32 municipalities · " + subtitle,
        "bounds": region["bounds"], "boundary": boundary, "boundarySource": AL20_SOURCE,
        "boundaryValues": {"path": boundary_path, "crs": "4326"},
        "base": "topography", "defaultLayer": "ndvi" if frames["ndvi"] else "topography",
        "start": "2017-01-01", "end": through, "coverage": coverage, "sourceIssues": list(issues.values()),
        "revision": uuid4().hex[:16], "layers": [*reference_layers, *satellite_layers(frames, ranges)],
        "bookmarks": [{"label": "Alhama", "position": [-2.57, 36.956], "zoom": 13},
                      {"label": "Rágol", "position": [-2.68, 36.996], "zoom": 13},
                      {"label": "Laujar", "position": [-2.892, 36.995], "zoom": 13}],
    }


def prepare_reference_layers(args, writer, region, through, *, stage=log_message):
    layers = []
    if args.terrain or args.terrain_layer or args.aerial or args.aerial_layer:
        from reference_maps import pack_aerial, pack_terrain
        if args.terrain or args.terrain_layer:
            layers.extend(pack_terrain(writer, region, fetch, None if args.terrain else args.terrain_layer, stage=stage))
        if args.aerial or args.aerial_layer:
            layers.extend(pack_aerial(writer, region, fetch, None if args.aerial else args.aerial_layer, stage=stage))
    if args.soils or args.watercourses or args.land_cover:
        from regional_vectors import pack_reference_vectors
        layers.extend(pack_reference_vectors(writer, region, soils=args.soils,
                                             watercourses=args.watercourses, land_cover=args.land_cover, stage=stage))
    weather_inputs = list(args.weather)
    if args.weather_provider:
        from weather_sources import download_weather
        for provider in dict.fromkeys(args.weather_provider):
            stage(f"Checking {provider} rainfall and temperature coverage")
            weather_inputs.append(download_weather(args.data_dir, provider, through, area=writer.target.stem, stage=stage))
    if weather_inputs:
        from weather import weather_layers
        stage("Rendering rainfall and temperature maps")
        layers.extend(weather_layers(writer, weather_inputs, region, through))
    if layers:
        stage(f"Checking {len(layers)} reference layers before publication")
    return layers


def prepare_windows(args, writer, progress, work, frames, ranges, requested, issues, publish, prepare_capture,
                    *, refresh=False):
    failed = 0
    for index, ((first, last), priority) in enumerate(work, 1):
        if args.pause_file and args.pause_file.is_file():
            publish(verify=False)
            log_message(f"Paused before {first}. Use --resume once the pause file is cleared.")
            return
        key = f"{first}/{last}/{'-'.join(requested)}"
        cached = None
        if not refresh:
            for existing_key in satellite_checkpoint_keys(first, last, requested):
                cached = writer.checkpoint("sentinel-2", existing_key)
                if cached is not None:
                    break
        if cached is None:
            if shutil.disk_usage(args.data_dir).free < 2 * 1024**3:
                raise ValueError(f"Disk space is low before {first} to {last}. Previous windows are staged for resume.")
            try:
                progress.new_window(first, last)
                log_message(f"{first} to {last}: checking source imagery")
                packed = prepare_capture(first, last)
                if not packed:
                    log_message(f"{first} to {last}: no usable new capture")
            except (OSError, RuntimeError, ValueError) as error:
                if not args.continue_on_source_error:
                    raise
                message = str(error).splitlines()[0][:300]
                failed += 1
                issues[key] = {"key": key, "from": str(first), "through": str(last), "layers": requested, "error": message}
                log_message(f"{first} to {last} remains unprepared. {message}")
                continue
            cached = writer.checkpoint("sentinel-2", key, {"frames": packed})
        issues.pop(key, None)
        for layer_id, observation in cached["frames"].items():
            if layer_id in requested:
                frames[layer_id][observation["captured"]] = observation
        for layer_id in requested:
            ranges[layer_id] = merge_ranges([*ranges[layer_id], [str(first), str(last)]])
        if (priority and cached["frames"]) or (args.publish_every and index % args.publish_every == 0):
            publish(verify=False)
    progress.stage("Validating the archive")
    publish(verify=True)
    if failed:
        raise RuntimeError(f"Published usable data. {failed} windows still need to be retried.")


def build_region(args):
    if (args.data_dir / AL20_HOLD).is_file():
        raise ValueError("The AL20 import is paused while the new boundary is under review.")
    target = args.data_dir / "al20.sqlite"
    staging = target.with_suffix(".partial")
    previous = read_manifest(target) if target.is_file() else None
    if previous and not (args.refresh or args.resume):
        raise ValueError("An AL20 archive is already published. Use --refresh to add dates.")
    if args.publish_every < 0 or args.publish_every and not args.append:
        raise ValueError("Provide a positive --publish-every interval with --append.")
    if args.pause_file and not args.append:
        raise ValueError("Use --pause-file with --append.")
    if args.prioritize_years and not args.append:
        raise ValueError("Use --prioritize-years with --append to publish years as they finish.")
    if args.append and not previous:
        raise ValueError("Append mode requires a published archive. Prepare the AL20 basemap first.")
    if args.append and staging.exists():
        raise ValueError("Finish the pending preparation with --resume before using append mode.")
    new_refresh = args.refresh and not args.resume
    if new_refresh and previous and not staging.exists() and not args.append:
        if shutil.disk_usage(target.parent).free < target.stat().st_size + 2 * 1024**3:
            raise ValueError("The disk needs space for a staged copy and new AL20 tiles.")
        shutil.copyfile(target, staging)
    start = args.start or (date.fromisoformat(previous["coverage"][-1][1]) - timedelta(days=7)
                           if args.refresh and previous and previous["coverage"] else date(2017, 1, 1))
    start = max(start, date(2017, 1, 1))
    through = args.through or datetime.now(timezone.utc).date()
    if through < start:
        raise ValueError("The end date must follow the start date.")
    if shutil.disk_usage(args.data_dir).free < 2 * 1024**3:
        raise ValueError("There is insufficient free space for map preparation.")

    cutline, boundary_path = region_boundary(args.data_dir)
    utm = geometry_bounds(cutline)
    region = {"utm": utm, "cutline": cutline, "bounds": lonlat_bounds(utm)}
    boundary = geojson(transform_geometry(cutline.SimplifyPreserveTopology(15), ANALYSIS_CRS, 4326))
    frames = {key: {} for key in ("ndvi", "ndmi", "rgb")}
    ranges = {key: [] for key in frames}
    requested = sorted(set(args.satellite_layer or frames))
    issues = {}
    if previous:
        issues = {entry["key"]: entry for entry in previous.get("sourceIssues", [])}
        for entry in previous["layers"]:
            if entry["id"] in frames:
                frames[entry["id"]] = {item["captured"]: item for item in entry["frames"]}
                ranges[entry["id"]] = entry.get("coverage", previous["coverage"])
    grids = {} if args.basemap_only else {size: grid_for(region, size) for size in (10, 20)}
    optical_end = max(str(through), previous["end"]) if previous else str(through)
    with ArchiveWriter(target, resume=args.resume or args.refresh, append=args.append) as writer, SatelliteProgress(args.data_dir) as progress:
        if new_refresh and not args.basemap_only and not args.append:
            with writer.db:
                writer.db.execute("DELETE FROM progress WHERE job = 'sentinel-2'")
        topo = region_topography(writer, region)
        layers = [layer("topography", "Topographic map", GROUP_BASE, "static", [topo], "IGN / CNIG", IGN_TOPO,
                        note="Regional topographic reference clipped to the AL20 municipalities.")]
        layers.extend(prepare_reference_layers(args, writer, region, through, stage=progress.stage))
        if previous:
            current_ids = {entry["id"] for entry in layers}
            layers.extend(entry for entry in previous["layers"] if entry["id"] not in current_ids and entry["kind"] != "satellite")

        def publish(verify):
            manifest = regional_manifest(layers, frames, ranges, region, boundary, boundary_path, optical_end, issues)
            writer.publish(manifest, verify=verify)
            count = ", ".join(f"{key} {len(entries)}" for key, entries in frames.items() if entries)
            log_message(f"Published {target} with regional captures ({count or 'none yet'}).")

        def prepare_capture(first, last):
            selected = select_scene(region["bounds"], (first, last), grids[20], requested,
                                    latest=last == through and last.weekday() not in (0, 3),
                                    receive=progress.bytes_received)
            if not selected:
                return {}
            _, captured, score, items = selected
            log_message(f"{first} to {last}: {captured} · {score:.1%} clear · {len(items)} source tiles")
            return scene_assets(writer, captured, score, items, grids, region, requested, progress)

        if args.basemap_only:
            publish(verify=True)
            return
        windows = list(weeks(start, through))
        work = prioritize_years(windows, frames, requested) if args.prioritize_years else ((window, False) for window in windows)
        prepare_windows(args, writer, progress, work, frames, ranges, requested, issues, publish, prepare_capture,
                        refresh=new_refresh)
