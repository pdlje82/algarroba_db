"""PTI-grid observations, complete rainfall periods and long-term changes."""
from calendar import monthrange
from datetime import date
from hashlib import sha256
import warnings

import numpy as np
from osgeo import gdal

from alhama import layer
from archive import ArchiveWriter, read_manifest
from geodata import NODATA, make_raster, pack_raster, ramp_legend
from ndvi_monthly import approved_grid
from rain_maps import derived_layers, saved_months
from rain_periods import validate_rain
from weather_sources import WEATHER_SOURCES, source_end, ncss_file, read_subset

NAME = "andarax.eco-rain.sqlite"
URL = "https://sarai-data.igme.es/rejilla-pti"
RAIN = [(0, "#eee3bd"), (10, "#9cd7d0"), (35, "#2cafa9"), (70, "#2673b8"), (150, "#39286d")]
ANOMALY = [(-80, "#914b2f"), (-20, "#d69152"), (0, "#f5efd7"), (20, "#46c6b2"), (80, "#2546a5")]


def daily_files(root, base, progress):
    field = WEATHER_SOURCES["pti"]["variables"][0]
    target = root / "sources/weather/andarax/pti/netcdf"
    target.mkdir(parents=True, exist_ok=True)
    regional = root / "sources/weather/pti/netcdf"
    try:
        last = min(date.today(), source_end(field[0]))
    except (OSError, RuntimeError, ValueError):
        last = max((date.fromisoformat(p.stem[-10:]) for folder in (regional, target)
                    for p in folder.glob("pr-????-01-01-????-??-??.nc")), default=None)
        if not last:
            raise ValueError("PTI-grid is offline. No local rainfall subsets were found.")
    bounds = base["bounds"]
    padded = [v + delta for v, delta in zip(bounds, (-.025, -.025, .025, .025))]
    for year in range(2008, last.year + 1):
        progress(stage="Checking PTI-grid daily rainfall", done=year - 2008, total=last.year - 2007, detail=str(year))
        start, stop = date(year, 1, 1), min(date(year, 12, 31), last)
        source = regional / f"pr-{start}-{stop}.nc"
        if source.exists():
            days, y, x, a = read_subset(source, "pr", start, stop, 0)
            if (x[0] <= bounds[0] and x[-1] >= bounds[2] and y[-1] <= bounds[1] and y[0] >= bounds[3]):
                yield days, y, x, a
                continue
        path = ncss_file(field, target, padded, start, stop)
        yield read_subset(path, "pr", start, stop, 0)


def monthly_totals(days, rain):
    for month in range(1, 13):
        selected = [i for i, d in enumerate(days) if d.month == month]
        count = monthrange(days[0].year, month)[1]
        if (len(selected) != count or len({days[i] for i in selected}) != count
                or any(days[i].year != days[0].year for i in selected)):
            continue
        data = rain[selected]
        valid = np.isfinite(data) & (data >= 0)
        yield date(days[0].year, month, 1), np.where(valid.all(axis=0), data.sum(axis=0), np.nan)


def _publish(writer, base, grid, layers, amounts, request, progress):
    extra, analysis = derived_layers(writer, base, grid, amounts, request, progress)
    digest = sha256()
    for item in layers + extra:
        for frame in item["frames"]:
            digest.update(frame["asset"].encode())
    writer.publish({**{k: base[k] for k in ("bounds", "boundary")}, "title": "PTI-grid rainfall",
                    "base": "eco-rain", "layers": layers + extra, "rain": analysis,
                    "start": str(min(amounts)), "end": str(max(amounts)),
                    "coverage": [], "revision": digest.hexdigest()[:16]})


def build_rain(root, progress, request=None, *, local_only=False):
    base = read_manifest(root / "andarax.sqlite")
    grid = approved_grid(base)
    target = root / NAME
    existing = read_manifest(target) if target.is_file() else {}
    if request is not None or local_only:
        request = validate_rain(request) if request is not None else None
        if existing.get("boundary") != base["boundary"]:
            raise ValueError("Prepare PTI-grid rainfall for this study area first.")
        layers = [item for item in existing["layers"] if item["id"] in {"eco-rain", "eco-rain-anomaly"}]
        progress(stage="Reading saved monthly rainfall", done=0, total=1)
        amounts = saved_months(root, layers, grid)
        with ArchiveWriter(target, append=True) as writer:
            _publish(writer, base, grid, layers, amounts, request, progress)
        return
    analysis = existing.get("rain")
    if analysis and existing.get("boundary") == base["boundary"]:
        request = {k: analysis[k] for k in ("months", "periodA", "periodB", "trend") if k in analysis}
    # Replicate native grid cell values to a clipped display grid. No spatial interpolation.
    h, w = grid["height"] // 8, grid["width"] // 8
    mask = grid["mask"][4::8, 4::8]
    amounts = {}
    for days, y, x, data in daily_files(root, base, progress):
        src_bounds = (x[0]-.0125, y[-1]-.0125, x[-1]+.0125, y[0]+.0125)
        for day, total in monthly_totals(days, data):
            src = make_raster(src_bounds, np.where(np.isfinite(total), total, NODATA).astype("float32"), 4326)
            values = gdal.Warp("", src, format="MEM", dstSRS="EPSG:25830", outputBounds=grid["bounds"],
                               width=w, height=h, dstNodata=NODATA, resampleAlg="near").ReadAsArray()
            amounts[day] = np.where(mask & (values >= 0), values, np.nan)
    if not amounts:
        raise ValueError("No complete monthly rainfall totals.")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        normals = {}
        for m in {d.month for d in amounts}:
            stack = np.stack([a for d, a in amounts.items() if d.month == m and d.year <= 2025])
            normals[m] = np.where(np.isfinite(stack).sum(axis=0) >= 10, np.nanmean(stack, axis=0), np.nan)
    layers = []
    with ArchiveWriter(target, resume=True, append=target.is_file()) as writer:
        for key, title, palette in (("eco-rain", "Monthly rainfall", RAIN),
                                    ("eco-rain-anomaly", "Rainfall anomaly", ANOMALY)):
            frames = []
            for n, (day, total) in enumerate(amounts.items(), 1):
                a = total if key == "eco-rain" else total - normals[day.month]
                if not np.isfinite(a).any():
                    continue
                a = np.where(np.isfinite(a), a, NODATA).astype("float32")
                asset = f"{key}-{day}-{sha256(a.tobytes()).hexdigest()[:16]}"
                frame = pack_raster(writer, asset, make_raster(grid["bounds"], a, names=[title], units=["mm"]),
                                    {"captured": str(day), "label": day.strftime("%B %Y"), "interval": "month"},
                                    base["bounds"], 10, palette=palette)
                frames.append(frame)
                if n == 1 or n % 12 == 0:
                    progress(stage=title, done=n, total=len(amounts), detail=str(day))
            if frames:
                note = ("Complete daily totals in millimetres. " if key == "eco-rain" else
                        "Monthly total minus the 2008–2025 mean for that calendar month. At least ten years required. ")
                layers.append(layer(key, title, "Water, moisture and climate", "event", frames,
                                    "CSIC PTI-grid · AEMET observations", URL, legend=ramp_legend(palette, "mm"),
                                    note=note + "The native 0.025° rainfall grid is clipped to the study area. "
                                    "Neighbouring plots may share a value. Missing days invalidate a monthly total.",
                                    resolution="~2.5 km"))
        _publish(writer, base, grid, layers, amounts, request, progress)
