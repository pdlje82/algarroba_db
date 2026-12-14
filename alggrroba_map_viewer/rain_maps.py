"""Complete period rainfall totals and changes from the archived PTI-grid observations."""
from datetime import date
from hashlib import sha256
import json

import numpy as np
from scipy.stats import theilslopes

from alhama import layer
from geodata import NODATA, keep_values, make_raster, pack_raster, ramp_legend, raster_bounds
from ndvi_observations import open_local
from rain_periods import (ANNUAL, MIN_TREND, PRESETS, complete_periods, defaults,
                          end_of_month, month_label, validate_rain, year_range)

SOURCE = "CSIC PTI-grid · AEMET observations"
GROUP = "Water, moisture and climate"
URL = "https://pti.climate.ifca.es/almacen-datos/PTI-grid"
NOTE = (" A total requires every day of each selected month. Blank cells lack complete observations. "
        "Values represent the native 0.025° grid. Nearby plots can share the same rainfall estimate.")
PERIOD = [(0, "#eee3bd"), (18, "#a9dfd9"), (32, "#3ab7b1"), (45, "#247cb6"), (68, "#39286d")]
SIGNED = [(-100, "#82401c"), (-50, "#c67d40"), (-15, "#efcb92"), (0, "#f7f5eb"),
          (15, "#b0d7eb"), (50, "#438fc1"), (100, "#184280")]
CONFIDENCE = [(-1, "#ab5d28"), (0, "#eee9d9"), (1, "#2465aa")]


def saved_months(root, layers, grid):
    """Use numerical GeoTIFFs, never values inferred from a colour ramp."""
    monthly = next((item for item in layers if item["id"] == "eco-rain"), None)
    if not monthly:
        raise ValueError("Prepare monthly PTI-grid rainfall before selecting custom periods.")
    amounts = {}
    for frame in monthly["frames"]:
        day = date.fromisoformat(frame["captured"])
        if day.day != 1 or day in amounts:
            raise ValueError("The monthly rainfall index is invalid. Refresh PTI-grid rainfall.")
        with open_local(root, frame["values"]) as ds:
            if (ds.GetSpatialRef().GetAuthorityCode(None) != "25830"
                    or not np.allclose(raster_bounds(ds), grid["bounds"], atol=.001, rtol=0)
                    or (ds.RasterYSize, ds.RasterXSize) != (grid["height"] // 8, grid["width"] // 8)):
                raise ValueError("The rainfall grid has changed. Refresh PTI-grid rainfall first.")
            band = ds.GetRasterBand(1)
            values = band.ReadAsArray().astype(np.float32)
            values[(values == band.GetNoDataValue()) | (values < 0) | ~np.isfinite(values)] = np.nan
            amounts[day] = values
    return amounts


def totals(amounts, months):
    periods = complete_periods(amounts, months)
    # NaN must propagate. A partly observed wet season cannot be treated as a dry one.
    summed = {year: np.sum([amounts[d] for d in dates], axis=0, dtype=np.float64)
              for year, dates in periods.items()}
    return periods, summed


def period_means(summed, period_a, period_b):
    """Both means use all requested years or remain blank for that cell."""
    def average(pair):
        return np.mean([summed[y] for y in year_range(summed, pair)], axis=0, dtype=np.float64)
    a, b = average(period_a), average(period_b)
    return np.stack((b - a, a, b))


def trend_maps(summed, years):
    """Slope and pointwise 95% Sen interval per decade. Use actual spacings for missing years."""
    if len(years) < MIN_TREND:
        raise ValueError(f"At least {MIN_TREND} complete years are required for a trend.")
    stack = np.stack([summed[y] for y in years])
    # The display grid replicates native PTI cells. Process each distinct series only once.
    data = stack.reshape(len(years), -1).T
    unique, inverse = np.unique(np.where(np.isfinite(data), data, NODATA), axis=0, return_inverse=True)
    stats = np.full((len(unique), 5), np.nan, dtype=np.float64)
    axis = np.asarray(years, dtype=np.int32)
    for i, values in enumerate(unique):
        valid = values != NODATA
        n = int(valid.sum())
        if n < MIN_TREND:
            continue
        estimate = theilslopes(values[valid], axis[valid], alpha=.95)
        low, high = 10 * estimate.low_slope, 10 * estimate.high_slope
        direction = 1 if low > 0 else -1 if high < 0 else 0
        stats[i] = (10 * estimate.slope, low, high, n, direction)
    grid = stats[inverse.reshape(-1)].T.reshape((5, *stack.shape[1:]))
    return grid[:4], grid[4]


def _raster(writer, base, grid, key, values, names, units, palette, spec):
    if not np.isfinite(values[0] if values.ndim == 3 else values).any():
        return None
    data = np.where(np.isfinite(values), values, NODATA).astype(np.float32)
    digest = sha256(json.dumps([spec, names, palette, list(grid["bounds"])], sort_keys=True).encode())
    digest.update(data.tobytes())
    asset = "eco-rain-" + key + "-" + digest.hexdigest()[:20]
    ds = make_raster(grid["bounds"], data, names=names, units=units)
    cached = writer.asset(asset)
    if cached and not (writer.target.parent / cached["values"]["path"]).is_file():
        if keep_values(writer.target, asset, ds)["path"] != cached["values"]["path"]:
            raise ValueError("Could not restore a saved rainfall raster.")
    return pack_raster(writer, asset, ds, spec, base["bounds"], 10, palette=palette)


def _layer(key, title, frames, palette, note, unit="mm", legend=None, kind="event"):
    return layer("eco-rain-" + key, title, GROUP, kind, frames, SOURCE, URL,
                 legend=legend or ramp_legend(palette, unit), note=note + NOTE, resolution="~2.5 km")


def _totals_layer(writer, base, grid, key, title, months, periods, summed):
    scale = len(months)
    palette = [(v * scale, c) for v, c in PERIOD]
    frames = []
    for year, dates in periods.items():
        end = end_of_month(dates[-1])
        label = f"{month_label(months)} · {year}" if key != "annual" else str(year)
        if dates[0].year != year:
            label = f"{month_label(months)} · {year - 1}/{year}"
        meta = {"captured": str(end), "label": label, "year": year, "interval": "year",
                "periodStart": str(dates[0]), "periodEnd": str(end), "months": list(months)}
        frame = _raster(writer, base, grid, key, summed[year], [title], ["mm"], palette, meta)
        if frame:
            frames.append(frame)
    if frames:
        return _layer(key, title, frames, palette, "Total rainfall in millimetres for " + month_label(months)
                      + ". Periods are assigned to the year in which they end.")


def _period_meta(pair, periods, months):
    first, last = pair
    end = end_of_month(periods[last][-1])
    return {"periodStart": str(periods[first][0]), "periodEnd": str(end), "captured": str(end),
            "label": f"{first}–{last} · {month_label(months)}", "months": list(months)}


def derived_layers(writer, base, grid, amounts, request, progress):
    if not amounts:
        raise ValueError("Prepare monthly PTI-grid rainfall before analysing periods.")
    annual = complete_periods(amounts, ANNUAL)
    if request is None and len(annual) >= MIN_TREND:
        request = defaults(annual)
    settings = validate_rain(request) if request is not None else None
    chosen = tuple(settings["months"]) if settings else ANNUAL
    custom = not any(chosen == months for _, months in PRESETS.values())
    scenarios = dict(PRESETS)
    if custom:
        scenarios["custom"] = ("Custom rainfall total", chosen)
    output = []
    total = len(scenarios) + 2
    selected = None
    for i, (key, (title, months)) in enumerate(scenarios.items()):
        progress(stage="Summing complete rainfall periods", done=i, total=total, detail=title)
        periods, summed = totals(amounts, months)
        result = _totals_layer(writer, base, grid, key, title, months, periods, summed)
        if result:
            output.append(result)
        if chosen == months:
            selected = (key, periods, summed)
    if not settings:
        return output, {}
    key, periods, summed = selected
    if not periods:
        raise ValueError("No complete years for these months.")
    a, b = settings["periodA"], settings["periodB"]
    years = year_range(summed, settings["trend"]) if "trend" in settings else sorted(summed)
    label = month_label(chosen)
    progress(stage="Comparing rainfall periods", done=total - 2, total=total, detail=label)
    delta = period_means(summed, a, b)
    # A single storm can dominate a short seasonal window. Keep a useful minimum
    # scale shared by windows up to six months so strong events stay distinguishable.
    span_months = max(6, len(chosen))
    contrast = [(v * span_months / 6, c) for v, c in SIGNED]
    a_label = f"{a[0]}–{a[1]}"
    b_label = f"{b[0]}–{b[1]}"
    frame = _raster(writer, base, grid, "difference", delta,
                    ["Later minus earlier", "Earlier mean", "Later mean"], ["mm"] * 3, contrast,
                    {**_period_meta([a[0], b[1]], periods, chosen),
                     "periodA": a, "periodB": b, "label": f"{b_label} − {a_label} · {label}"})
    if not frame:
        raise ValueError("No cells have complete rainfall observations in both periods.")
    output.append(_layer("difference", "Rainfall change", [frame], contrast,
                         f"Mean {label} rainfall in {b_label} minus {a_label}, in millimetres per period. "
                         "Both means require every selected year. Brown indicates drier conditions and blue wetter. "
                         "The GeoTIFF contains the difference, earlier mean and later mean.", kind="static"))

    progress(stage="Estimating Theil–Sen rainfall trends", done=total - 1, total=total, detail=label)
    if len(years) >= MIN_TREND:
        trends, confidence = trend_maps(summed, years)
        span = [years[0], years[-1]]
        meta = _period_meta(span, periods, chosen)
        palette = [(v * span_months / 12, c) for v, c in SIGNED]
        trend = _raster(writer, base, grid, "trend", trends, ["Theil–Sen slope", "Lower 95% bound",
                        "Upper 95% bound", "Complete periods"], ["mm/decade"] * 3 + ["years"], palette, meta)
        signal = _raster(writer, base, grid, "confidence", confidence, ["95% interval direction"],
                         ["class"], CONFIDENCE, meta)
        if trend and signal:
            note = (f"Theil–Sen trend of {label} rainfall in {span[0]}–{span[1]}, using at least "
                    f"{MIN_TREND} complete periods. The 95% interval assumes independent years. "
                    "It is evaluated per grid cell without correcting for multiple comparisons.")
            output.append(_layer("trend", "Rainfall trend", [trend], palette,
                                 "Median slope of all pairs, in millimetres per decade. The GeoTIFF contains "
                                 "the slope, lower and upper 95% limits and number of complete periods. " + note,
                                 unit="mm/decade", kind="static"))
            legend = [{"text": title, "color": c} for title, (_, c) in
                      zip(("Drier", "Unresolved", "Wetter"), CONFIDENCE)]
            output.append(_layer("confidence", "Trend confidence", [signal], CONFIDENCE,
                                 "Brown and blue indicate the 95% slope interval lies below or above zero. "
                                 "Neutral means the interval includes zero. " + note, legend=legend, kind="static"))
    progress(stage="Rainfall analysis ready", done=total, total=total, detail=label)
    return output, {**settings, "totalLayer": "eco-rain-" + key, "trendYears": [years[0], years[-1]]}
