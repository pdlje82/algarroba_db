"""Manual 48 h fog inputs, sampled at the forecast models' own grid points.

Use Open-Meteo's public endpoint for non-commercial use only. Credit and disclose
processing in the viewer (https://open-meteo.com/en/terms). The forecasts can
include interpolated hours. A timestamp is a valid time, not an issue time.
"""

from datetime import timedelta, timezone
import gzip
from http.client import HTTPException
import json
import math
from threading import Lock
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np

from fog_weather import VARIABLES

API = "https://api.open-meteo.com/v1/forecast"
MODELS = ("icon", "ukmo")
SOURCES = {"icon": "icon_eu", "ukmo": "ukmo_global_deterministic_10km"}
DOCS = {"icon": "https://open-meteo.com/en/docs/dwd-api",
        "ukmo": "https://open-meteo.com/en/docs/ukmo-api"}
CREDIT = ("Forecasts by Open-Meteo (DWD ICON Europe and UK Met Office Global), CC BY 4.0. "
          "Algarroba converts winds, masks underground levels and estimates local fog conditions.")
LEVELS = (1000, 925, 850, 700, 600)
PROFILE = {"level_z": ("geopotential_height", "m"), "level_t": ("temperature", "°C"),
           "level_d": ("dew_point", "°C")}
BATCH = 24
MAX_BYTES = 2 * 1024**2
_LOCK = Lock()
_SENT = []


def _points(model, bounds):
    west, south, east, north = bounds
    if not (-5 <= west <= east <= -1 and 36 <= south <= north <= 39):
        raise ValueError("Choose a forecast area in the mainland study region.")
    # Sample ICON's irregular mesh near its nominal spacing. UKMO publishes
    # a regular 2560 x 1920 grid. Keep the actual returned coordinates for
    # both, with a surrounding ring so edge locations can use neighbours.
    dx, dy = (.07, .055) if model == "icon" else (360 / 2560, 180 / 1920)
    xs = range(math.floor(west / dx) - 1, math.ceil(east / dx) + 2)
    ys = range(math.floor(south / dy) - 1, math.ceil(north / dy) + 2)
    if len(xs) * len(ys) > 600:
        raise ValueError("The forecast request is too large. Check the mainland boundary.")
    return [(round(y * dy, 6), round(x * dx, 6)) for y in ys for x in xs]


def _variables(model):
    fields = dict(VARIABLES)
    # DWD stopped publishing visibility in Nov 2026. Never substitute zero.
    if model == "ukmo":
        fields["visibility"] = "m"
    for variable, unit in PROFILE.values():
        fields.update({f"{variable}_{level}hPa": unit for level in LEVELS})
    return fields


def _check(cancelled):
    if cancelled():
        raise InterruptedError("Forecast update cancelled.")


def _wait(seconds, cancelled):
    end = time.monotonic() + seconds
    while (delay := end - time.monotonic()) > 0:
        _check(cancelled)
        time.sleep(min(.25, delay))


def _reserve(cost, report, cancelled):
    # Per-process weighted allowance shared by both models and retries.
    # https://open-meteo.com/en/pricing (locations x variables / 10).
    while True:
        _check(cancelled)
        with _LOCK:
            now = time.monotonic()
            _SENT[:] = [(stamp, n) for stamp, n in _SENT if now - stamp < 86400]
            if (sum(n for _, n in _SENT) + cost > 9000 or
                    sum(n for stamp, n in _SENT if now - stamp < 3600) + cost > 4500):
                raise RuntimeError("Forecast request allowance reached. Try again later.")
            recent = [(stamp, n) for stamp, n in _SENT if now - stamp < 61]
            if sum(n for _, n in recent) + cost <= 540:
                _SENT.append((now, cost))
                return
            delay = 61 - (now - recent[0][0])
        report(f"Waiting {math.ceil(delay)} s for Open-Meteo's next request window")
        _wait(delay, cancelled)


def _request(model, points, first, fields, report, cancelled):
    params = {"models": SOURCES[model], "latitude": ",".join(str(y) for y, _ in points),
              "longitude": ",".join(str(x) for _, x in points),
              "cell_selection": "nearest", "elevation": ",".join(["nan"] * len(points)),
              "wind_speed_unit": "ms", "timeformat": "unixtime", "timezone": "GMT",
              "hourly": ",".join(fields), "start_hour": first.strftime("%Y-%m-%dT%H:00"),
              "end_hour": (first + timedelta(hours=48)).strftime("%Y-%m-%dT%H:00")}
    request = Request(API + "?" + urlencode(params),
                      headers={"Accept-Encoding": "gzip", "User-Agent": "Algarroba/FogExplorer"})
    for attempt in range(3):
        _reserve(math.ceil(len(points) * len(fields) / 10), report, cancelled)
        report("Reading Open-Meteo forecast" if not attempt else "Retrying Open-Meteo forecast")
        _check(cancelled)
        try:
            with urlopen(request, timeout=20) as response:
                stream = (gzip.GzipFile(fileobj=response) if response.headers.get("Content-Encoding") == "gzip"
                          else response)
                raw = stream.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError("Open-Meteo forecast response exceeded the size limit.")
                return json.loads(raw)
        except (HTTPException, OSError, EOFError, json.JSONDecodeError) as error:
            if isinstance(error, HTTPError):
                if error.code == 429:
                    raise RuntimeError("Open-Meteo request limit reached (HTTP 429). Try again later.") from error
                if error.code not in (408, 500, 502, 503, 504) or attempt == 2:
                    raise RuntimeError(f"Open-Meteo forecast unavailable (HTTP {error.code}).") from error
            if attempt == 2:
                raise RuntimeError("Could not read the Open-Meteo forecast. Check the connection and retry.") from error
            _wait(2 ** (attempt + 1), cancelled)


def _decode(record, point, times, fields):
    if not isinstance(record, dict) or record.get("utc_offset_seconds") != 0:
        raise ValueError("Expected an Open-Meteo forecast in UTC.")
    lat, lon, height = (record.get(k) for k in ("latitude", "longitude", "elevation"))
    if (not all(type(v) in (float, int) and math.isfinite(v) for v in (lat, lon, height))
            or abs(lat - point[0]) > .12 or abs(lon - point[1]) > .15 or not -500 <= height <= 5000):
        raise ValueError("Unexpected Open-Meteo forecast location or model elevation.")
    units, values = record.get("hourly_units"), record.get("hourly")
    if (not isinstance(units, dict) or units.get("time") != "unixtime" or not isinstance(values, dict)
            or not np.array_equal(values.get("time"), times)):
        raise ValueError("Expected 49 consecutive UTC forecast timestamps including the previous hour.")

    def field(name):
        if units.get(name) != fields[name]:
            raise ValueError(f"Unexpected Open-Meteo units for {name}.")
        data = np.asarray(values.get(name), dtype=np.float32)
        if data.shape != times.shape or np.isinf(data).any():
            raise ValueError(f"Invalid forecast series for {name}.")
        return data

    t, d, speed, direction, low, cloud, solar = map(field, VARIABLES)
    visibility = field("visibility") if "visibility" in fields else np.full_like(t, np.nan)
    if ((speed < 0).any() or (direction < 0).any() or (direction > 360).any() or (visibility < 0).any()
            or any(((cover < 0) | (cover > 100)).any() for cover in (low, cloud))):
        raise ValueError("Unexpected wind, visibility or cloud values in the forecast.")
    angle = np.deg2rad(np.where(speed == 0, 0, direction))
    result = dict(lat=lat, lon=lon, height=height, t=t, d=d, u=-speed * np.sin(angle), v=-speed * np.cos(angle),
                  low=low, cloud=cloud, solar=solar, visibility=visibility)
    for key, (variable, _) in PROFILE.items():
        result[key] = np.stack([field(f"{variable}_{level}hPa") for level in LEVELS], axis=1)
    usable = result["level_z"] > height
    for key in PROFILE:
        result[key][~usable] = np.nan
    return result


def fetch(model, bounds, start, stage, cancelled):
    """Return unique model centres with hourly arrays for start−1 h through start+47 h."""
    if model not in MODELS or start.utcoffset() is None:
        raise ValueError("Choose a supported forecast model and a timezone-aware start hour.")
    start = start.astimezone(timezone.utc)
    if start.minute or start.second or start.microsecond:
        raise ValueError("Choose a forecast starting on a whole UTC hour.")
    first = start - timedelta(hours=1)
    times = int(first.timestamp()) + np.arange(49) * 3600
    points = _points(model, bounds)
    fields = _variables(model)
    cells = {}
    for offset in range(0, len(points), BATCH):
        batch = points[offset:offset + BATCH]
        records = _request(model, batch, first, fields, lambda msg: stage(msg, offset, len(points)), cancelled)
        _check(cancelled)
        if len(batch) == 1 and isinstance(records, dict):
            records = [records]
        if not isinstance(records, list) or len(records) != len(batch):
            raise ValueError("Open-Meteo returned an incomplete forecast grid.")
        for record, point in zip(records, batch):
            row = _decode(record, point, times, fields)
            cells.setdefault((row["lat"], row["lon"]), row)
        stage("Forecast locations checked", offset + len(batch), len(points))
    result = {k: np.asarray([row[k] for row in cells.values()], dtype=np.float32)
              for k in next(iter(cells.values()))}
    if not np.any(np.logical_and.reduce([np.isfinite(result[k][:, 1:]) for k in ("t", "d", "u", "v", "low", "cloud")])):
        raise ValueError("No usable surface forecast from Open-Meteo.")
    return result
