"""Fetch the Andarax ERA5-Land hourly subset from EODC using an isolated Python environment."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import numpy as np


EPOCH = date(1950, 1, 2)
FIELDS = {
    "t2m": ("2m_temperature", "air_temperature", "int16", "K", .01, 273.15, -32768),
    "tp": ("pressure_precipitation", "lwe_thickness_of_precipitation_amount", "uint16", "m", .00001, 0, 65535),
}


def last_day(exclusive):
    # The sample at the following 00 UTC closes each day's precipitation total.
    limit = datetime.fromisoformat(exclusive)
    if limit.tzinfo:
        limit = limit.astimezone(timezone.utc)
    if limit.minute or limit.second or limit.microsecond:
        raise ValueError("Unexpected EODC hourly cutoff.")
    return (limit - timedelta(hours=25)).date()


def selection(request, metadata):
    if set(request) != {"first", "through", "bounds"}:
        raise ValueError("Expected first, through and bounds.")
    first = date.fromisoformat(request["first"])
    latest = last_day(metadata["frontier"]["time"])
    consolidated = last_day(metadata["consolidated_until"]["time"])
    through = min(latest, date.fromisoformat(request["through"]))
    if not date(1990, 1, 1) <= first <= through or consolidated > latest:
        raise ValueError("Check the requested dates and EODC hourly coverage.")
    bounds = np.asarray(request["bounds"], dtype=float) * 10
    if bounds.shape != (4,) or not np.allclose(bounds, np.rint(bounds), atol=1e-5, rtol=0):
        raise ValueError("Expected ERA5-Land grid centres at 0.1 degree intervals.")
    west, south, east, north = map(round, bounds)
    if not (-1800 <= west <= east < 1800 and -900 <= south <= north <= 900):
        raise ValueError("Invalid ERA5-Land grid bounds.")
    indices = (slice(24 * (first - EPOCH).days, 24 * ((through - EPOCH).days + 1) + 1),
               slice(900 - north, 901 - south), slice(1800 + west, 1801 + east))
    return through, consolidated, indices


def variable(group, name, indices):
    _, standard, dtype, units, scale, offset, missing = FIELDS[name]
    data = group[name]
    attrs = data.attrs
    dims = ("time", "latitude", "longitude")
    if (data.metadata.dimension_names != dims or data.dtype != np.dtype(dtype) or data.fill_value != missing
            or attrs["standard_name"] != standard or attrs["units"] != units or attrs["_FillValue"] != missing
            or attrs["scale_factor"] != scale or attrs["add_offset"] != offset):
        raise ValueError(f"Unexpected EODC packing or units for {name}.")
    if name == "tp" and (attrs.get("cell_methods") != "time: sum (interval: 1 hour)"
                         or not attrs.get("comment", "").startswith("Hourly de-accumulated:")
                         or "hour ending at t" not in attrs["comment"]):
        raise ValueError("Expected hourly ERA5-Land precipitation ending at each timestamp.")
    if group["time"].attrs["calendar"] != "proleptic_gregorian":
        raise ValueError("Unexpected EODC calendar.")
    for i, (axis, unit, part) in enumerate(zip(dims, ("hours since 1950-01-02 00:00:00",
                                                    "degrees_north", "degrees_east"), indices)):
        coord = group[axis]
        points = np.arange(part.start, part.stop)
        expected = (points if axis == "time" else
                    (900 - points) / 10 if axis == "latitude" else (points - 1800) / 10)
        if (coord.metadata.dimension_names != (axis,) or coord.attrs["units"] != unit
                or coord.shape != (data.shape[i],) or part.stop > data.shape[i]
                or not np.allclose(coord[part], expected, atol=1e-5, rtol=0)):
            raise ValueError(f"Unexpected EODC {axis} grid for {name}.")
    return data


def read(request, repo, open_group):
    # Both variables must belong to the same immutable snapshot.
    session = repo.readonly_session(branch="main")
    through, consolidated, indices = selection(request, repo.get_metadata())
    _, rows, cols = indices
    result = dict(through=str(through), consolidated=str(consolidated), snapshot=session.snapshot_id,
                  latitude=(900 - np.arange(rows.start, rows.stop)) / 10,
                  longitude=(np.arange(cols.start, cols.stop) - 1800) / 10)
    for name, (family, _, _, _, scale, offset, missing) in FIELDS.items():
        group = open_group(store=session.store, path="time/" + family, mode="r", use_consolidated=False)
        data = variable(group, name, indices)
        print(f"Reading ERA5-Land {name} through {through}", flush=True)
        raw = data[indices]
        values = raw.astype(np.float64) * scale + offset
        values[raw == missing] = np.nan
        if not np.isfinite(values).any(axis=(1, 2)).all():
            raise ValueError(f"EODC returned a missing hour for {name}.")
        result[name] = values
    return result


def main(request_path, output_path):
    import icechunk
    import zarr
    request = json.loads(Path(request_path).read_bytes())
    print("Checking EODC ERA5-Land availability", flush=True)
    storage = icechunk.s3_storage(bucket="era5land", prefix="v1", endpoint_url="https://objects.eodc.eu",
                                  region="default", anonymous=True, force_path_style=True)
    result = read(request, icechunk.Repository.open(storage), zarr.open_group)
    np.savez_compressed(output_path, **result)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as error:
        # Never pass connection diagnostics, environment details or input contents to the viewer.
        sys.exit(f"ERA5-Land could not be read from EODC ({type(error).__name__}).")
