"""USGS LandsatLook catalogue and opt-in per-band M2M fallback. No GIS imports."""
import json
import os
import re
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from uuid import uuid4

from archive import profile_directory
from download_failure import DownloadFailed
import provider_status as providers

CATALOGUE = "https://landsatlook.usgs.gov/stac-server/search"
COLLECTION = "landsat-c2l2-sr"
_USGS = "https://landsatlook.usgs.gov/data/collection02/level-2/standard/"
_AZURE = "https://landsateuwest.blob.core.windows.net/landsat-c2/level-2/standard/"
_AFRICA = "https://deafrica-landsat.s3.af-south-1.amazonaws.com/collection02/level-2/standard/"
_SERVICE = "https://m2m.cr.usgs.gov/api/api/json/stable/"
_PRODUCT = re.compile(r"(LT05|LE07|LC08|LC09)_(L2SP|L2SR)_(\d{6})_(\d{8})_(\d{8})_02_(T1|T2|RT)")
_DATASETS = {"LT05": "tm", "LE07": "etm", "LC08": "ot", "LC09": "ot"}
_lock = Lock()
_session = None
_expires = 0


def _credentials():
    try:
        info = json.loads(profile_directory().with_name("usgs-m2m.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        info = {}
    if isinstance(info, dict) and all(isinstance(info.get(k), str) and info[k].strip() for k in ("username", "token")):
        return info["username"].strip(), info["token"].strip()
    return os.environ.get("USGS_M2M_USERNAME", "").strip(), os.environ.get("USGS_M2M_TOKEN", "").strip()


def usgs_configured():
    return all(_credentials())


def _band_key(match, band):
    product = match[0]
    sensor, _, tile, day, _, _ = match.groups()
    path = dict(tm="tm", etm="etm", ot="oli-tirs")[_DATASETS[sensor]]
    red = 4 if sensor.startswith("LC") else 3
    suffix = {"red": f"SR_B{red}", "nir08": f"SR_B{red+1}", "qa_pixel": "QA_PIXEL", "qa_radsat": "QA_RADSAT"}
    return f"{path}/{day[:4]}/{tile[:3]}/{tile[3:]}/{product}/{product}_{suffix[band]}.TIF"


def mirror_band(item, band):
    """Public copy of the exact USGS file, including its processing date and tier."""
    href = item["assets"][band]
    product = href.split("/")[-2] if "/" in href else ""
    match = _PRODUCT.fullmatch(product)
    if not match:
        return None
    sensor, level, tile, day, _, tier = match.groups()
    if item["id"] != f"{sensor}_{level}_{tile}_{day}_02_{tier}":
        return None
    key = _band_key(match, band)
    return _AFRICA + key if href == _AZURE + key else None


def normalize(item, bands):
    """Match Collection 2 processing dates, platforms and cache IDs across both catalogues."""
    product = item["id"].removesuffix("_SR")
    match = _PRODUCT.fullmatch(product)
    if not match:
        raise ValueError("Unexpected USGS Landsat Collection 2 product.")
    sensor, level, tile, day, _, tier = match.groups()
    assets = {}
    for band in bands:
        name = _band_key(match, band)
        if item["assets"][band]["href"] != _USGS + name:
            raise ValueError("The USGS band does not match the requested Landsat product.")
        # Identical logical paths preserve every pre-existing crop/daily cache key.
        assets[band] = {"href": _AZURE + name}
    return {**item, "assets": assets, "id": f"{sensor}_{level}_{tile}_{day}_02_{tier}",
            "properties": {**item["properties"], "platform": f"landsat-{int(sensor[-2:])}"}}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # The M2M token must never follow a redirect.


class _DownloadRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or not re.fullmatch(
                r"(?:[a-z0-9.-]+\.usgs\.gov|usgs-landsat\.s3(?:\.us-west-2)?\.amazonaws\.com)", target.netloc):
            raise DownloadFailed("Unexpected USGS download destination.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _range_source(url):
    # M2M can issue bundle links and URLs that only support whole-file reads.
    # Accept only a Cloud Optimized GeoTIFF served in byte ranges.
    request = Request(url, headers={"Range": "bytes=0-7"})
    with build_opener(_DownloadRedirect()).open(request, timeout=25) as response:
        if response.status != 206 or not response.headers.get("Content-Range", "").startswith("bytes 0-7/"):
            raise DownloadFailed("USGS did not support a partial band download.")
        header = response.read(8)
        providers.received("usgs", len(header))
        if header[:4] not in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"):
            raise DownloadFailed("USGS did not return a TIFF band.")
        return response.geturl()


def _post(action, payload, key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-Auth-Token"] = key
    request = Request(_SERVICE + action, data=json.dumps(payload).encode(), headers=headers)
    try:
        with build_opener(_NoRedirect()).open(request, timeout=25) as response:
            result = json.load(response)
    except HTTPError as error:
        if key and error.code in (401, 403):
            _invalidate(key)
        raise
    if result.get("errorCode") or "data" not in result:
        # Never pass M2M messages, URLs or response bodies into the import log.
        if action == "login-token" or "AUTH" in str(result.get("errorCode", "")):
            if key:
                _invalidate(key)
            raise DownloadFailed("USGS denied access. Check your M2M username and application token.")
        raise DownloadFailed("USGS could not supply the requested individual Landsat band.")
    return result["data"]


def _invalidate(key):
    global _session
    with _lock:
        if _session == key:
            _session = None


def _login():
    global _session, _expires
    with _lock:
        if not _session or monotonic() >= _expires:
            username, token = _credentials()
            if not username or not token:
                raise DownloadFailed("USGS image fallback requires a USGS M2M username and token.")
            _session = _post("login-token", {"username": username, "token": token})
            if not isinstance(_session, str) or not _session:
                raise DownloadFailed("USGS denied access. Check your M2M token.")
            _expires = monotonic() + 1800
        return _session


def _options(product, key):
    # USGS M2M band workflow. Only remove the temporary list created by this request.
    dataset = "landsat_" + _DATASETS[product[:4]] + "_c2_l2"
    query = {"listId": "algarroba_" + uuid4().hex, "datasetName": dataset}
    _post("scene-list-add", {**query, "idField": "displayId", "entityIds": [product]}, key)
    try:
        choices = _post("download-options", query, key)
        return [option for group in choices for option in group.get("secondaryDownloads") or ()
                if option.get("available")]
    finally:
        _post("scene-list-remove", {"listId": query["listId"]}, key)


def _band_url(band, key):
    label = "algarroba_" + uuid4().hex
    payload = {"label": label, "downloads": [{"entityId": band["entityId"], "productId": band["id"]}]}
    result = _post("download-request", payload, key)
    ready = result.get("availableDownloads")
    if not ready and result.get("preparingDownloads"):
        sleep(3)
        downloads = _post("download-retrieve", {"label": label}, key)
        ready = downloads.get("available") or downloads.get("requested")
    if not ready or len(ready) != 1 or ready[0].get("entityId", band["entityId"]) != band["entityId"]:
        raise DownloadFailed("The requested USGS band is not yet available. Retry later.")
    url = ready[0]["url"]
    target = urlsplit(url)
    if target.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+\.usgs\.gov", target.netloc):
        raise DownloadFailed("Unexpected USGS band address.")
    return url


def signed_bands(hrefs):
    """Yield short-lived URLs only for the requested individual bands, never product bundles."""
    product = hrefs[0].rpartition("/")[0].rpartition("/")[2]
    if not _PRODUCT.fullmatch(product) or not all(url.startswith(_AZURE) and
            url.split("/")[-2] == product for url in hrefs):
        raise DownloadFailed("Invalid Landsat product for USGS fallback.")
    key = _login()
    options = _options(product, key)
    for href in hrefs:
        filename = href.rsplit("/", 1)[-1].removesuffix(".TIF")
        match = next((opt for opt in options if (opt.get("displayId") or "").removesuffix(".TIF") == filename
                      or opt["entityId"].endswith("_" + filename + "_TIF")), None)
        if not match:
            raise DownloadFailed("USGS has no matching individual band for this Landsat processing date.")
        yield _range_source(_band_url(match, key))
