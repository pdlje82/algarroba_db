"""Cache the public acquisition metadata needed to screen Andarax observations."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from urllib.parse import urlsplit

from osgeo import ogr

from regional import COLLECTIONS, STAC, fetch, group_candidates
from satellite_import import START, read_record, write_record
from satellite_progress import log_message

PLANETARY = "https://planetarycomputer.microsoft.com/api"
LANDSAT_COLLECTION = "landsat-c2-l2"
LANDSAT_PLATFORMS = ("landsat-8", "landsat-9")
FIELDS = ("id", "collection", "geometry", "properties.datetime", "properties.platform")
SENTINEL_FIELDS = (
    "properties.grid:code", "properties.mgrs:utm_zone", "properties.mgrs:latitude_band",
    "properties.mgrs:grid_square", "properties.sat:relative_orbit", "properties.created",
    "properties.earthsearch:boa_offset_applied", "assets.scl.href", "assets.red.href",
    "assets.red.raster:bands", "assets.nir.href", "assets.nir.raster:bands",
)


def pages(endpoint, body):
    expected = urlsplit(endpoint)
    visited = set()
    while True:
        page = json.loads(fetch(endpoint, body=body, timeout=40))
        yield from page["features"]
        link = next((entry for entry in page["links"] if entry["rel"] == "next"), None)
        if not link:
            return
        url = urlsplit(link["href"])
        if (url.scheme, url.netloc, url.path.rstrip("/")) != (expected.scheme, expected.netloc, expected.path.rstrip("/")):
            raise ValueError(f"Unexpected catalogue pagination at {url.netloc}.")
        if link.get("method") == "POST":
            body = {**body, **link["body"]}
            key = json.dumps(body, sort_keys=True)
            endpoint = link["href"]
        else:
            endpoint, body = link["href"], None
            key = endpoint
        if key in visited:
            raise ValueError(f"The catalogue repeated a page at {expected.netloc}.")
        visited.add(key)


def read_year(folder, boundary, bounds, year, through, landsat):
    first, last = date(year, 1, 1), min(date(year, 12, 31), through)
    source = "landsat" if landsat else "sentinel"
    path = folder / f"{source}-{first}-{last}.json"
    saved = read_record(path)
    if saved.get("boundary") == boundary:
        return saved["days"]
    study = ogr.CreateGeometryFromJson(json.dumps(boundary))
    body = {
        "collections": [LANDSAT_COLLECTION] if landsat else list(COLLECTIONS), "bbox": bounds,
        "datetime": f"{first}T00:00:00Z/{last}T23:59:59Z", "limit": 100,
        "fields": {"include": [*FIELDS, *(("assets.qa_pixel.href",) if landsat else SENTINEL_FIELDS)],
                   "exclude": ["links", "bbox", "stac_extensions"]},
    }

    def intersecting():
        for item in pages(PLANETARY + "/stac/v1/search" if landsat else STAC, body):
            if landsat and item["properties"]["platform"] not in LANDSAT_PLATFORMS:
                continue
            footprint = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
            if study.Intersects(footprint):
                item.pop("geometry")
                yield item

    if landsat:
        selected = {}
        for item in intersecting():
            if item.get("assets", {}).get("qa_pixel", {}).get("href"):
                day = item["properties"]["datetime"][:10]
                selected.setdefault(day, []).append(item)
    else:
        selected = group_candidates(intersecting(), ("ndvi",), first, last)
    write_record(path, {"boundary": boundary, "days": selected})
    log_message(f"Inventoried {len(selected):,} {source} dates for {year}.")
    return selected


def inventory(root, manifest, through, *, landsat=False):
    folder = root / "sources" / "andarax" / "ndvi-screening"
    folder.mkdir(parents=True, exist_ok=True)
    args = (folder, manifest["boundary"], manifest["bounds"])
    days = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        jobs = [executor.submit(read_year, *args, year, through, landsat) for year in range(START.year, through.year + 1)]
        for job in jobs:
            days.update(job.result())
    return days
