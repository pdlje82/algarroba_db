"""Per-run transfer counters and temporary backoff for regional satellite imports.

The regional worker owns a dedicated process. Its pool threads share one
monitor, while unrelated jobs and the viewer run with monitoring disabled.
"""
from collections import deque
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
import errno
import json
import math
import re
from threading import RLock
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from download_failure import DownloadFailed, InvalidSourceFile, describe_download_failure

NAMES = {
    "microsoft": "Microsoft Planetary Computer",
    "deafrica": "Digital Earth Africa · Landsat",
    "nasa": "NASA Earthdata",
    "usgs": "USGS Landsat",
    "element84": "Element 84 Earth Search",
    "sentinel-cogs": "Sentinel COGs on AWS",
    "copernicus": "Copernicus Data Space",
}
_OPERATIONS = ("catalogue", "image")
_lock = RLock()
_run = None


def check_storage(error):
    """Local storage failures cannot be recovered by deferring an image."""
    if isinstance(error, (PermissionError, FileNotFoundError, FileExistsError, NotADirectoryError, IsADirectoryError)):
        raise error
    if isinstance(error, OSError) and error.errno in (
            errno.ENOSPC, errno.EIO, errno.EROFS, errno.ENOMEM, errno.EMFILE, errno.EFBIG):
        raise error
    if isinstance(error, RuntimeError) and re.search(
            r"no space left on device|not enough (?:free )?(?:space on the disk|disk space)|disk quota exceeded",
            str(error), re.I):
        raise OSError("Insufficient disk space for the monthly NDVI archive.") from None


def _provider(path):
    # Only inspect the hostname. Never persist URLs, signatures or request headers.
    host = urlsplit(path.removeprefix("/vsicurl/")).hostname or ""
    if host.endswith(".blob.core.windows.net") or host == "planetarycomputer.microsoft.com":
        return "microsoft"
    if host == "deafrica-landsat.s3.af-south-1.amazonaws.com":
        return "deafrica"
    if host.endswith(".nasa.gov") or host == "d1nklfio7vscoe.cloudfront.net":
        return "nasa"
    if host.endswith(".usgs.gov") or host in ("usgs-landsat.s3.amazonaws.com", "usgs-landsat.s3.us-west-2.amazonaws.com"):
        return "usgs"
    if host.startswith("sentinel-cogs.") and host.endswith(".amazonaws.com"):
        return "sentinel-cogs"
    if host.startswith("e84-earth-search-sentinel-data.") or host.endswith(".element84.com"):
        return "element84"
    if host.endswith(".dataspace.copernicus.eu"):
        return "copernicus"


def _retry_after(error):
    value = getattr(error, "headers", None)
    value = value and value.get("Retry-After")
    if not value:
        return 0
    try:
        if str(value).strip().isdigit():
            return int(value)
        return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
    except (ValueError, TypeError, OverflowError):
        return 0


def _failure(provider, operation, error):
    # Even wrapped exceptions may contain a signed URL. Map only known facts to text.
    match = re.search(r"\bHTTP(?:[ /][\d.]+)?(?:\s+(?:error|response|status|code))*[ :=]+([45]\d\d)\b",
                      str(error), re.I)
    code = error.code if isinstance(error, HTTPError) else int(match[1]) if match else None
    if code:
        reason = describe_download_failure(RuntimeError(f"HTTP {code}"), NAMES[provider], earthdata=provider == "nasa")
    elif isinstance(error, (ConnectionError, TimeoutError, URLError)):
        reason = "Connection interrupted or timed out."
    elif "denied access" in str(error).lower() or "token" in str(error).lower():
        reason = "Access unavailable. Check your provider credentials."
    else:
        reason = f"The {operation} could not be read."
    return code, reason


class _Monitor:
    def __init__(self, gdal):
        self.gdal = gdal
        self.last = self.start = time.monotonic()
        self.rows = {key: dict(id=key, name=name, catalogue=0, image=0, active=0, fallbacks=0, errors=0,
                               bytesReceived=0, bytesPerSecond=0) for key, name in NAMES.items()}
        self.samples = {key: deque([(self.start, 0)]) for key in NAMES}
        self.failures = {}
        self.until = {}
        self.previous = {}

    def sample(self, now):
        if not self.gdal or now - self.last < .8:
            return
        self.last = now
        try:
            stats = json.loads(self.gdal.NetworkStatsGetAsSerializedJSON() or "{}")
            totals = {}
            for handler in stats.get("handlers", {}).values():
                for path, file in handler.get("files", {}).items():
                    key = _provider(path)
                    if key:
                        count = sum(m.get("downloaded_bytes", 0) for m in file.get("methods", {}).values())
                        totals[key] = totals.get(key, 0) + count
            for key, count in totals.items():
                self.rows[key]["bytesReceived"] += max(0, count - self.previous.get(key, 0))
            self.previous = totals
            # Bound GDAL's per-URL statistics for multi-night imports.
            if not any(row["active"] for row in self.rows.values()):
                self.gdal.NetworkStatsReset()
                self.previous = {}
        except (ValueError, RuntimeError, TypeError, AttributeError):
            # A counter must never invalidate a successful crop.
            self.gdal = None

    def snapshot(self, final):
        now = time.monotonic()
        if final:
            self.last = -math.inf
        self.sample(now)
        result = []
        for key, row in self.rows.items():
            samples = self.samples[key]
            if now - samples[-1][0] >= .8:
                samples.append((now, row["bytesReceived"]))
            while len(samples) > 1 and samples[1][0] <= now - 10:
                samples.popleft()
            elapsed = now - samples[0][0]
            speed = round((row["bytesReceived"] - samples[0][1]) / elapsed) if elapsed >= 1 and not final else 0
            cooldown = {op: math.ceil(self.until[key, op] - now) for op in _OPERATIONS
                        if self.until.get((key, op), 0) > now and not final}
            result.append(dict(row, cooldown=cooldown, bytesPerSecond=speed))
        return result


@contextmanager
def tracking():
    global _run
    try:
        from osgeo import gdal
    except ImportError:
        gdal = None
    if not getattr(gdal, "NetworkStatsGetAsSerializedJSON", None):
        gdal = None
    config = "CPL_VSIL_NETWORK_STATS_ENABLED"
    with _lock:
        if _run is not None:
            raise RuntimeError("Satellite monitoring is already active.")
        if gdal:
            previous = gdal.GetConfigOption(config)
            gdal.SetConfigOption(config, "YES")
            gdal.NetworkStatsReset()
        _run = _Monitor(gdal)
    try:
        yield
    finally:
        with _lock:
            _run = None
            if gdal:
                gdal.NetworkStatsReset()
                gdal.SetConfigOption(config, previous)


def enabled():
    return _run is not None


def available(provider, operation="image"):
    with _lock:
        return not _run or _run.until.get((provider, operation), 0) <= time.monotonic()


def received(provider, byte_count):
    with _lock:
        if _run and byte_count > 0:
            _run.rows[provider]["bytesReceived"] += byte_count


def snapshot(*, final=False):
    with _lock:
        return _run.snapshot(final) if _run else []


@contextmanager
def attempt(provider, operation, *, fallback=False):
    run = _run
    if not run:
        yield
        return
    key = provider, operation
    with _lock:
        row = run.rows[provider]
        if not available(*key):
            raise DownloadFailed(f"{row['name']} {operation} requests are temporarily paused.")
        row["active"] += 1
    try:
        yield
    except InvalidSourceFile:
        # A corrupt object is specific to one asset. The service responded
        # normally, so unrelated scenes must not trip the outage cooldown.
        with _lock:
            row["errors"] += 1
            row["lastError"] = "The provider stored a web page in place of a satellite band."
            row["lastOperation"] = operation
            run.failures[key] = 0
        raise
    except Exception as error:
        check_storage(error)
        code, reason = _failure(provider, operation, error)
        with _lock:
            row["errors"] += 1
            row["lastError"] = reason
            row["lastOperation"] = operation
            failures = run.failures.get(key, 0) + 1
            run.failures[key] = failures
            delay = _retry_after(error)
            if code == 429:
                delay = max(120, delay)
            elif failures >= 3 and code != 404:
                delay = max(60, delay)
            if delay:
                run.until[key] = max(run.until.get(key, 0), time.monotonic() + delay)
        raise
    else:
        with _lock:
            row[operation] += 1
            if fallback:
                row["fallbacks"] += 1
            run.failures[key] = 0
    finally:
        with _lock:
            row["active"] -= 1
