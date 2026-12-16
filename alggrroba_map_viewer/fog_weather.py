"""Shared hourly ERA5 inputs for the historical fog explorer, stored by native cell.

API and variable definitions: https://open-meteo.com/en/docs/historical-weather-api
Hersbach et al. (2023), ERA5 single levels: https://doi.org/10.24381/cds.adbb2d47
The public endpoint is for non-commercial use. See https://open-meteo.com/en/terms
and https://open-meteo.com/en/pricing for attribution and weighted request limits.
"""

from datetime import datetime, timezone
import gzip
from http.client import HTTPException
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zipfile import BadZipFile

import numpy as np

from archive import preparation_lock, read_record, write_record

API = "https://archive-api.open-meteo.com/v1/archive"
DOCS = "https://open-meteo.com/en/docs/historical-weather-api"
CREDIT = ("Weather data by Open-Meteo (Copernicus Climate Change Service, ERA5), CC BY 4.0. "
          "Algarroba converted 10 m wind speed and direction to east and north components.")
START = datetime(2021, 1, 1, tzinfo=timezone.utc)
STOP = datetime(2026, 1, 1, tzinfo=timezone.utc)
TIMES = np.arange(int(START.timestamp()), int(STOP.timestamp()), 3600)
VARIABLES = {
    "temperature_2m": "°C", "dew_point_2m": "°C",
    "wind_speed_10m": "m/s", "wind_direction_10m": "°",
    "cloud_cover_low": "%", "cloud_cover": "%", "shortwave_radiation": "W/m²",
}
FIELDS = ("t", "d", "u", "v", "low", "cloud", "solar")
VERSION = "era5-2021-2025-v1"


def points(root):
    """Deduplicate nearest ERA5 centres from all approved mainland terrain pixels."""
    with np.load(root / "regional" / "fog" / "terrain.npz", allow_pickle=False) as data:
        lat = np.round(data["lat"] * 4) / 4
        lon = np.round(data["lon"] * 4) / 4
    if lat.shape != lon.shape or not (np.isfinite(lat).all() and np.isfinite(lon).all()):
        raise ValueError("Invalid fog terrain coordinates. Rebuild the regional terrain first.")
    return sorted(set(zip(lat.tolist(), lon.tolist())))


def request_url(lat, lon):
    return API + "?" + urlencode({
        "latitude": lat, "longitude": lon, "cell_selection": "nearest",
        "models": "era5", "elevation": "nan", "wind_speed_unit": "ms",
        "hourly": ",".join(VARIABLES), "start_date": "2021-01-01",
        "end_date": "2025-12-31", "timezone": "GMT", "timeformat": "unixtime",
    })


def decode(payload, lat, lon):
    if not isinstance(payload, dict) or not isinstance(payload.get("hourly_units"), dict):
        raise ValueError("Malformed Open-Meteo weather response.")
    if (payload.get("latitude") != lat or payload.get("longitude") != lon
            or payload.get("utc_offset_seconds") != 0):
        raise ValueError("Unexpected ERA5 cell or time zone.")
    units = payload["hourly_units"]
    if any(units.get(name) != unit for name, unit in VARIABLES.items()):
        raise ValueError("Unexpected ERA5 units.")
    rows = payload["hourly"]
    if not np.array_equal(rows["time"], TIMES):
        raise ValueError("Expected uninterrupted hourly UTC timestamps from 2021 through 2025.")
    t, d, speed, direction, low, cloud, solar = (
        np.asarray(rows[key], dtype=np.float32) for key in VARIABLES)
    if any(x.shape != TIMES.shape for x in (t, d, speed, direction, low, cloud, solar)):
        raise ValueError("Missing hourly values in the ERA5 response.")
    if (speed < 0).any() or (direction < 0).any() or (direction > 360).any():
        raise ValueError("Unexpected wind speed or direction in the ERA5 response.")
    # Meteorological direction is clockwise from north, pointing into the wind.
    radians = np.deg2rad(np.where(speed == 0, 0, direction))
    u, v = -speed * np.sin(radians), -speed * np.cos(radians)
    return dict(zip(FIELDS, (t, d, u, v, low, cloud, solar)))


def reserve(folder, stage=None):
    # At most 131 weighted calls per point (1,826 days / 14), including retries.
    # Limit our share to 4 requests/min, 36/hour and 72/day across restarts.
    path = folder / "requests.json"
    now = time.time()
    times = [t for t in read_record(path).get("sent", []) if now - t < 86400]
    if len(times) >= 72 or len([t for t in times if now - t < 3600]) >= 36:
        raise RuntimeError("Weather download paused to respect Open-Meteo limits. "
                           "Resume later. Completed cells are saved.")
    if len(times) >= 4 and times[-4] + 61 > now:
        delay = min(61, times[-4] + 61 - now)
        if stage:
            stage(f"Waiting {int(delay) + 1} s for Open-Meteo's next request window")
        time.sleep(delay)
    write_record(path, {"sent": times + [time.time()]})


def fetch(folder, lat, lon, stage, index, total):
    request = Request(request_url(lat, lon), headers={"Accept-Encoding": "gzip",
                                                      "User-Agent": "Algarroba/FogExplorer"})
    for attempt in range(3):
        reserve(folder, lambda message: stage(message, index, total))
        stage(f"Reading 2021–2025 ERA5 weather at {lat}, {lon}", index, total)
        try:
            with urlopen(request, timeout=60) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return decode(json.loads(raw), lat, lon)
        except (HTTPException, OSError, EOFError, ValueError, TypeError, KeyError) as error:
            if isinstance(error, HTTPError) and 400 <= error.code < 500:
                reason = "request limit reached" if error.code == 429 else "request refused"
                raise RuntimeError(f"Open-Meteo {reason} (HTTP {error.code}). "
                                   "Resume later to reuse completed cells.") from error
            if attempt == 2:
                raise RuntimeError(f"Could not read Open-Meteo ERA5 at {lat}, {lon}. "
                                   f"Resume to retry. {error}") from error
            stage(f"Retrying ERA5 at {lat}, {lon}. Completed cells are saved.", index, total)
            time.sleep(2 ** (attempt + 1))


def load_cells(path, cells):
    """Reject damaged or mismatched checkpoints. Explicit null values stay missing."""
    try:
        with np.load(path, allow_pickle=False) as data:
            if str(data["version"]) != VERSION:
                return None
            if not np.array_equal(np.column_stack((data["lat"], data["lon"])), cells):
                return None
            values = {key: data[key] for key in FIELDS}
        valid = np.ones((len(cells), len(TIMES)), dtype=bool)
        for key, x in values.items():
            if x.shape != valid.shape or x.dtype != np.float32 or np.isinf(x).any():
                return None
            if key in ("low", "cloud") and ((x < 0).any() or (x > 100).any()):
                return None
            valid &= np.isfinite(x)
        if valid.any(axis=1).all():
            return values
    except (OSError, EOFError, BadZipFile, KeyError, ValueError):
        pass
    return None


def save_cells(path, cells, values):
    pending = path.with_suffix(".pending.npz")
    lat, lon = zip(*cells)
    np.savez_compressed(pending, version=VERSION, source="ERA5", url=DOCS,
                        attribution=CREDIT, license_url="https://creativecommons.org/licenses/by/4.0/",
                        start=START.isoformat(), step_seconds=3600, lat=lat, lon=lon, **values)
    if load_cells(pending, cells) is None:
        raise ValueError("Could not verify the ERA5 weather file. Resume to retry.")
    pending.replace(path)


def prepare(root, stage):
    """Publish a verified, complete set atomically. Keep checkpoints on interruption."""
    folder = Path(root) / "regional" / "fog"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "weather.npz"
    with preparation_lock(folder / "weather"):
        cells = points(Path(root))
        total = len(cells)
        if not total:
            raise ValueError("No ERA5 cells overlap the approved study area.")
        checkpoints = [folder / f"{VERSION}-{lat}-{lon}.npz" for lat, lon in cells]
        if load_cells(target, cells) is None:
            rows = []
            for index, (cell, path) in enumerate(zip(cells, checkpoints)):
                row = load_cells(path, [cell])
                if row is None:
                    row = {k: v[None, :] for k, v in fetch(folder, *cell, stage, index, total).items()}
                    save_cells(path, [cell], row)
                rows.append(row)
                stage("Hourly ERA5 cells ready", index + 1, total)
            save_cells(target, cells, {k: np.concatenate([r[k] for r in rows]) for k in FIELDS})
        for path in checkpoints:
            path.unlink(missing_ok=True)
        stage("Hourly ERA5 weather ready", total, total)
    return target
