"""Regional Sentinel-2 L2A supplements. Match the ESA product, never just a date."""

from functools import lru_cache
import json
import re
from urllib.error import HTTPError

from osgeo import gdal

from download_failure import DownloadFailed
import provider_status as providers
import regional

_CDSE = "https://stac.dataspace.copernicus.eu/v1/search"
_COGS = {
    "element84": "https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/sentinel-2-c1-l2a",
    "sentinel-cogs": "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs",
}
_SAFE = re.compile(r"(S2[ABC])_MSIL2A_(\d{8}T\d{6})_N\d{4}_R(\d{3})_T(\d{2}[A-Z]{3})_\d{8}T\d{6}\.SAFE")
_ERRORS = (KeyError, TypeError, ValueError, OSError, RuntimeError)


def _copernicus(bounds, first, last):
    # Discovery only. Never fetch full JP2 files or an entire SAFE bundle.
    params = {"collections": "sentinel-2-l2a", "bbox": regional.clipped_bbox(bounds),
              "datetime": f"{first}T00:00:00Z/{last}T23:59:59Z", "limit": 100}
    url, visited, results = _CDSE, set(), {}
    while url:
        if url in visited or not (url == _CDSE or url.startswith(_CDSE + "?")):
            raise ValueError("Unexpected Copernicus catalogue pagination.")
        visited.add(url)
        page = json.loads(regional.fetch(url, params, timeout=30))
        for feature in page["features"]:
            product = feature["id"] + ".SAFE"
            match = _SAFE.fullmatch(product)
            props = feature["properties"]
            day = props["datetime"][:10]
            if not match or match[2][:8] != day.replace("-", "") or not str(first) <= day <= str(last):
                raise ValueError("Unexpected Copernicus Sentinel-2 product.")
            results[product] = props.get("eopf:datastrip_id") or ""
        link = next((v for v in page["links"] if v["rel"] == "next"), None)
        url, params = (link["href"], None) if link else (None, None)
    return results


def _resolve(product, datastrip, *, moisture=False):
    # Copernicus can list a newer reprocessing than Earth Search. Use
    # Copernicus to locate each acquisition, then save the actual AWS STAC
    # record, including its processing version, before any pixels are read.
    try:
        return _match("element84", product, datastrip, discovery=True, moisture=moisture)
    except _ERRORS as error:
        providers.check_storage(error)
        # Older acquisitions may predate the Collection 1 COG archive.
        # Only a missing C1 item establishes that the older archive should
        # determine the primary product for this newly discovered scene.
        missing = isinstance(error, HTTPError) and error.code == 404
    return _match("sentinel-cogs", product, datastrip, discovery=missing, moisture=moisture)


def monthly_candidates(bounds, first, last, requested=("ndvi",)):
    try:
        with providers.attempt("element84", "catalogue"):
            items = regional.stac_items(bounds, first, last)
            return regional.group_candidates(items, requested, first, last)
    except _ERRORS as error:
        providers.check_storage(error)
    try:
        with providers.attempt("copernicus", "catalogue", fallback=True):
            records = _copernicus(bounds, first, last)
        items = (_resolve(product, strip, moisture="ndmi" in requested) for product, strip in records.items())
        return regional.group_candidates(items, requested, first, last)
    except _ERRORS as error:
        providers.check_storage(error)
        raise DownloadFailed("No complete matching Sentinel-2 catalogue. Retry this period.") from None


@lru_cache(maxsize=256)
def _match(provider, product, datastrip, *, discovery=False, moisture=False):
    """Once an item is selected, require the exact processing baseline and generation."""
    match = _SAFE.fullmatch(product)
    if not match:
        raise ValueError("No verifiable Sentinel-2 product identity.")
    platform, date, tile = match[1], match[2][:8], match[4]
    if provider == "sentinel-cogs":
        # Separate overpasses can share a tile and date. Check both names.
        names = [f"{platform}_{tile}_{date}_{n}_L2A" for n in (0, 1)]
    else:
        start = re.search(r"_S(\d{8}T\d{6})_N", datastrip)
        if not start:
            raise ValueError("No verifiable Sentinel-2 datastrip.")
        names = [f"{platform}_T{tile}_{start[1]}_L2A"]
    folder = f"{_COGS[provider]}/{int(tile[:2])}/{tile[2]}/{tile[3:]}/{date[:4]}/{int(date[4:6])}"
    for name in names:
        # Both sets of STAC item JSONs are public objects on AWS. This
        # independent route stays available during an Earth Search outage.
        try:
            with providers.attempt("sentinel-cogs", "catalogue", fallback=True):
                scene = json.loads(regional.fetch(f"{folder}/{name}/{name}.json", timeout=25))
                actual = scene["properties"]["s2:product_uri"]
                acquired = _SAFE.fullmatch(actual)
                if scene["id"] != name or not acquired or acquired.groups() != match.groups():
                    continue
                if not discovery and actual != product:
                    continue
                bands = (("nir08", "B8A"), ("swir16", "B11")) if moisture else (("red", "B04"), ("nir", "B08"))
                for key, band in (*bands, ("scl", "SCL")):
                    if scene["assets"][key]["href"] != f"{folder}/{name}/{band}.tif":
                        raise ValueError("Unexpected Sentinel-2 band address.")
                return scene
        except HTTPError as error:
            if error.code != 404 or name == names[-1]:
                raise
    raise DownloadFailed("No identical Sentinel-2 processing version in the alternate archive.")


def monthly_band(item, name, grid):
    """Read only the requested window using each COG's own scale and offset."""
    legacy = item.get("collection") == "sentinel-2-l2a"
    order = ("sentinel-cogs", "element84") if legacy else ("element84", "sentinel-cogs")
    for index, provider in enumerate(order):
        if not providers.available(provider, "image"):
            continue
        alternate = bool(index)
        try:
            if alternate:
                props = item["properties"]
                scene = _match(provider, props["s2:product_uri"], props.get("s2:datastrip_id") or "",
                               moisture=name in regional.BANDS_20)
            else:
                scene = item
            with providers.attempt(provider, "image", fallback=alternate):
                with gdal.config_options({"GDAL_HTTP_MAX_RETRY": "0"}, thread_local=True):
                    return regional._read_asset(scene, name, grid, ranges_only=True)
        except _ERRORS as error:
            providers.check_storage(error)
    raise DownloadFailed("No readable matching Sentinel-2 band. The date remains pending.")
