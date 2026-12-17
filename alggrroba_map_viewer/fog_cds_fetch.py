"""CDS / ecCodes bridge. Only the viewer environment needs the provider libraries.

Run by fog_cerra in a separate process. Never return credentials, provider
exception text, signed URLs or unfiltered logs to the local viewer.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlparse

import numpy as np


class SourceError(ValueError):
    """Only deterministic, local messages are suitable for the progress panel."""


# ECMWF CERRA product user guide, Tables 1 and 2. Be explicit about the
# quantity, level and units. Do not rely on the sequence of messages in a GRIB.
FIELDS = {
    "2m_temperature": (167, "t", "K"),
    "2m_relative_humidity": (260242, "rh", "%"),
    "10m_wind_speed": (207, "speed", "m/s"),
    "10m_wind_direction": (260260, "direction", "deg"),
    "low_cloud_cover": (3073, "low", "%"),
    "total_cloud_cover": (228164, "cloud", "%"),
    "surface_solar_radiation_downwards": (169, "energy", "J/m2"),
    "orography": (228002, "height", "m"),
    "temperature": (130, "level_t", "K"),
    "relative_humidity": (157, "level_rh", "%"),
    "specific_cloud_liquid_water_content": (246, "liquid", "kg/kg"),
}
UNITS = {
    "K": {"K"}, "%": {"%", "percent"}, "m/s": {"m s**-1", "m/s", "m s-1"},
    "deg": {"degree", "degrees", "Degree true", "degree true", "deg", "Degree"},
    "J/m2": {"J m**-2", "J m-2", "J/m^2", "J/m2"}, "m": {"m"},
    "kg/kg": {"kg kg**-1", "kg/kg", "kg kg-1"},
}


def coordinates(area):
    """Return rounded lattice centres from south to north, then west to east."""
    n, w, s, e = (round(20*v) for v in area)
    return np.repeat(np.arange(s, n+1), e-w+1)/20, np.tile(np.arange(w, e+1), n-s+1)/20


def _order(ec, handle, area):
    lat, lon = coordinates(area)
    if ec.codes_get(handle, "gridType") != "regular_ll" or ec.codes_get(handle, "numberOfPoints") != len(lat):
        raise SourceError("CDS did not crop the CERRA grid. Stopped before requesting more data.")
    y = ec.codes_get_array(handle, "latitudes")
    x = (ec.codes_get_array(handle, "longitudes") + 180) % 360 - 180
    order = np.lexsort((x, y))
    if not (np.allclose(y[order], lat, rtol=0, atol=1e-5) and
            np.allclose(x[order], lon, rtol=0, atol=1e-5)):
        raise SourceError("The returned CERRA coordinates differ from the requested mainland grid.")
    return order


def decode(ec, file, query, cycles):
    """Read one scope-checked GRIB. Times are UTC forecast origins plus lead hours."""
    fields = {FIELDS[k][0]: FIELDS[k][1:] for k in query["variable"]}
    levels = [int(h[:-2]) for h in query.get("height_level", [])]
    leads = [int(h) for h in query.get("leadtime_hour", ["0"])]
    clock = {int(dt.strftime("%Y%m%d%H%M")): i for i, dt in enumerate(cycles)}
    cells = len(coordinates(query["area"])[0])
    shape = (len(clock), len(leads), len(levels) or 1)
    data = {key: np.full((*shape, cells), np.nan, np.float32) for key, _ in fields.values()}
    seen = {key: np.zeros(shape, bool) for key in data}
    order = grid = None
    while (handle := ec.codes_grib_new_from_file(file)) is not None:
        try:
            def get(name):
                return ec.codes_get(handle, name)
            digest = get("md5GridSection")
            if order is None or digest != grid:
                order, grid = _order(ec, handle, query["area"]), digest
            field = fields.get(get("paramId"))
            if not field or get("units") not in UNITS[field[1]]:
                raise SourceError("Unexpected CERRA variable or units. Check the CDS product before continuing.")
            name = field[0]
            level = 0
            if levels:
                if get("typeOfLevel") != "heightAboveGround" or get("level") not in levels:
                    raise SourceError("Unexpected CERRA height above ground.")
                level = levels.index(get("level"))
            origin = clock.get(get("dataDate")*10000 + get("dataTime"))
            step = int(get("endStep"))
            if origin is None or step not in leads or get("stepUnits") != 1:
                raise SourceError("Unexpected CERRA forecast cycle or lead time.")
            valid = cycles[origin] + timedelta(hours=step)
            if (get("validityDate")*10000 + get("validityTime") != int(valid.strftime("%Y%m%d%H%M"))):
                raise SourceError("Unexpected CERRA observation time.")
            if name == "energy" and (get("stepType") != "accum" or get("startStep") != 0):
                raise SourceError("Expected accumulated solar energy since the start of each CERRA forecast.")
            i = origin, leads.index(step), level
            if seen[name][i]:
                raise SourceError("CDS returned duplicate CERRA fields for one time and level.")
            seen[name][i] = True
            values = ec.codes_get_values(handle)[order]
            if get("bitmapPresent"):
                values[values == get("missingValue")] = np.nan
            data[name][i] = values
        finally:
            ec.codes_release(handle)
    if not all(mask.all() for mask in seen.values()):
        raise SourceError("Incomplete CERRA file. Some UTC hours, levels or variables are missing. Resume to retry.")
    if any(not np.isfinite(a).any() for a in data.values()):
        raise SourceError("A CERRA variable has no usable cells. Resume to retry.")
    return {key: field.reshape(-1, shape[-1], cells).transpose(2, 0, 1) if levels
            else field.reshape(-1, cells).T for key, field in data.items()}


def _result(client, product, query, ticket):
    # Remember a queued CDS request across cancellation or loss of connectivity.
    # A job identifier is not an access token. Reopening it requires the caller's CDS account.
    from ecmwf.datastores.processing import ProcessingFailedError
    import requests
    digest = sha256(json.dumps([product, query], sort_keys=True).encode()).hexdigest()
    if ticket.is_file():
        saved = json.loads(ticket.read_text())
        if saved.get("digest") == digest and re.fullmatch(r"[a-zA-Z0-9-]{1,128}", saved.get("id", "")):
            try:
                return client.client.get_results(saved["id"])
            except ProcessingFailedError:
                ticket.unlink(missing_ok=True)
                raise
            except requests.HTTPError as error:
                if error.response.status_code not in (404, 410):
                    raise
    job = client.retrieve(product, query)
    temp = ticket.with_suffix(".pending")
    temp.write_text(json.dumps(dict(id=job.request_id, digest=digest)))
    temp.replace(ticket)
    try:
        return job.get_results()
    except ProcessingFailedError:
        ticket.unlink(missing_ok=True)
        raise


def transfer(result, target, limit):
    """Require a bounded advertised size before starting any transfer."""
    import requests
    size = result.content_length
    if not (0 < size <= limit):
        raise SourceError("CDS returned an unexpectedly large or empty CERRA result. Check regional cropping.")
    if urlparse(result.location).scheme != "https":
        raise SourceError("CDS did not return a secure download address.")
    from provider_status import _retry_after

    # A CDS job can take an hour to finish. Retry only the bounded file GET
    # here, without resubmitting the job or attaching the CDS token.
    delays = (5, 20, 60)
    for attempt in range(len(delays) + 1):
        try:
            return _receive(result.location, target, size)
        except requests.exceptions.SSLError:
            raise
        except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError,
                requests.HTTPError) as error:
            response = error.response
            code = getattr(response, "status_code", None)
            if isinstance(error, requests.HTTPError) and code not in (408, 429, 500, 502, 503, 504):
                raise
            delay = _retry_after(response)
            if attempt == len(delays) or delay > 900:
                raise
            time.sleep(max(delay, delays[attempt], 60 if code == 429 else 0))


def _receive(url, target, size):
    import requests
    # Reopen the target from byte zero on each attempt.
    received = 0
    with requests.get(url, stream=True, timeout=(15, 90)) as response:
        response.raise_for_status()
        with target.open("wb") as file:
            for chunk in response.iter_content(128*1024):
                received += len(chunk)
                if received > size:
                    raise SourceError("CERRA transfer exceeded its declared size. Stopped safely.")
                file.write(chunk)
    if received != size:
        raise requests.exceptions.ChunkedEncodingError("CERRA transfer ended early.")
    return received


def run(task, output):
    import cdsapi
    import eccodes
    import requests
    product, query = task["product"], task["query"]
    ticket = output.with_suffix(".job")
    raw = output.with_suffix(".grib")
    client = cdsapi.Client(url="https://cds.climate.copernicus.eu/api", verify=True, quiet=True,
                           progress=False, retry_max=3, sleep_max=45, wait_until_complete=False)
    if not hasattr(client, "client"):
        raise SourceError("Configure a current CDS personal access token. The legacy key format is unsupported.")
    result = _result(client, product, query, ticket)
    try:
        try:
            size = transfer(result, raw, task["limit"])
        except requests.HTTPError as error:
            if getattr(error.response, "status_code", None) in (404, 410):
                raise SourceError("The CDS download expired. Resume to submit this request again.") from None
            raise
        cycles = [datetime.fromisoformat(t) for t in task["cycles"]]
        with raw.open("rb") as file:
            values = decode(eccodes, file, query, cycles)
        with output.open("wb") as file:
            np.savez(file, transferred=size, **values)
        ticket.unlink(missing_ok=True)
    except SourceError:
        # A fresh request can recover a malformed or incomplete result.
        ticket.unlink(missing_ok=True)
        raise
    finally:
        raw.unlink(missing_ok=True)


def message(error):
    if isinstance(error, SourceError):
        return str(error)
    text = str(error).lower()
    code = getattr(getattr(error, "response", None), "status_code", None)
    if isinstance(error, (ImportError, ModuleNotFoundError)):
        return "Install requirements-cds.txt in the viewer environment to use CERRA."
    if code == 401 or "key" in text and "invalid" in text:
        return "CDS authentication failed. Check your Climate Data Store personal access token."
    if "licen" in text or "terms of use" in text:
        return "CDS requires licence acceptance. Check both Download tabs under Climate Data Store setup and then resume."
    if code == 403:
        return "CDS refused access (HTTP 403). Check your account and the two dataset permissions before resuming."
    if code == 429:
        return "CDS is limiting requests. Wait before resuming the saved CERRA download."
    if any(word in text for word in ("croppedrepresentation", "area", "grid", "invalid request")):
        return "CDS rejected the regional CERRA request. Check support for cropping with a regular grid."
    if code and 500 <= code <= 599:
        return f"CDS service error (HTTP {code}). Resume later."
    return "Could not read the CERRA request. Check connectivity, CDS access and ecCodes installation, then resume."


if __name__ == "__main__":
    try:
        run(json.load(sys.stdin), Path(sys.argv[1]))
    except Exception as error:
        print("CERRA_ERROR " + message(error), flush=True)
        sys.exit(1)
