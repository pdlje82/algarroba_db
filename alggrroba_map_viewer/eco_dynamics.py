"""Annual vegetation dynamics and same-season, matched wildfire comparisons.

All statistics use clear, calibrated observations from the monthly release.
The second band of annual maps includes the supported estimates as a separate
sensitivity check. Unobserved cells never become zeros.
"""
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from hashlib import sha256
import json
import re
import sqlite3

import numpy as np
from osgeo import gdal, ogr
from scipy.spatial import cKDTree

from alhama import layer
from archive import ArchiveWriter, data_directory, preparation_lock, read_manifest
from geodata import ANALYSIS_CRS, NDVI, NODATA, cutline_mask, keep_values, make_raster, pack_raster, ramp_legend, raster_bounds, transform_geometry
from import_products import GROUP_VEGETATION
from ndvi_monthly import UNCALIBRATED, approved_grid
from ndvi_observations import open_local, signature
from ndvi_series import archive_name
from terrain import area
from wildfire_catalog import ALHAMA, TERQUE
from wildfire_data import wildfire_payload


ARCHIVE = "andarax.eco.sqlite"
METHOD = "annual-and-recovery-v1"
PILOTS = (ALHAMA, TERQUE)
FOLDER = Path("sources/andarax/eco")
SOURCE = "Monthly NDVI · USGS Landsat, Sentinel-2 and NASA HLS"
LINK = "https://hls.gsfc.nasa.gov/data-products/"
MAGNITUDE = [(0, "#272f4e"), (.1, "#387e89"), (.2, "#66bd9c"), (.35, "#e1da81"), (.6, "#e08746")]
SIGNED = [(-.3, "#9d4772"), (-.1, "#dc9981"), (0, "#ede7c7"), (.1, "#81c5b5"), (.3, "#15546c")]
HEALTH = [(0, "#9e3341"), (50, "#df9058"), (75, "#f5d992"), (90, "#8ccb92"), (100, "#278b79"), (130, "#214c73")]
SPECS = {
    "annual": ("Annual greenness", "NDVI", NDVI, "Median monthly greenness for the calendar year."),
    "amplitude": ("Seasonal fluctuation", "NDVI", MAGNITUDE, "90th minus 10th percentile of monthly greenness."),
    "summer": ("Summer persistence", "NDVI", NDVI, "Median July to September greenness. Irrigated crops can stay green too."),
    "winter": ("Winter greenness", "NDVI", NDVI, "Median greenness from the previous December through February."),
    "contrast": ("Seasonal contrast", "NDVI", SIGNED, "Winter minus summer greenness. Positive values mean greener winters."),
    "median": ("Three-year greenness", "NDVI", NDVI, "Median of three consecutive annual medians. Fire windows excluded."),
    "stability": ("Three-year variability", "NDVI", [(v / 4, c) for v, c in MAGNITUDE],
                  "Standard deviation of three consecutive annual medians. Smaller values mean greater stability. Fire windows excluded."),
    "trend": ("Long-term trend", "NDVI/decade", SIGNED, "Median pairwise slope across at least eight valid years. Includes disturbances."),
    "sensitivity": ("Gap sensitivity", "NDVI", [(v / 3, c) for v, c in SIGNED],
                    "Annual greenness including supported estimates minus the observed-only annual median. "
                    "Blue means estimates raise the annual value. Both medians must pass the observation rules."),
    "quality": ("Observation quality", "%", HEALTH[:5], "Percentage of the twelve months with a calibrated direct observation."),
    "controls": ("Matched unburned areas", "class", [(1, "#4adefc"), (2, "#ff8254")],
                 "Blue shows selected reference cells. Orange shows the mapped fire inside the study region."),
    "recovery": ("Greenness recovery", "%", HEALTH, "Annual median greenness as a percentage of expected greenness, adjusted using nearby matched controls."),
}


def _observations(root, frames, grid, cells, progress):
    measured = np.full((len(frames), len(cells)), np.nan, np.float32)
    supported = np.full_like(measured, np.nan)
    for i, frame in enumerate(frames):
        with open_local(root, frame["values"]) as ds:
            if (ds.RasterCount < 6 or ds.RasterXSize != grid["width"] or ds.RasterYSize != grid["height"]
                    or ds.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)
                    or not np.allclose(raster_bounds(ds), grid["bounds"], rtol=0, atol=.001)):
                raise ValueError(f"Monthly grid mismatch at {frame['captured']}.")
            values, evidence, flags = ds.ReadAsArray(band_list=[1, 2, 6]).reshape(3, -1)[:, cells]
        usable = (values >= -1) & (values <= 1) & (flags >= 0) & ((flags.astype(int) & UNCALIBRATED) == 0)
        measured[i] = np.where(usable & (evidence == 1), values, np.nan)
        supported[i] = np.where(usable & np.isin(evidence, [1, 2, 3]), values, np.nan)
        if i % 6 == 0 or i == len(frames) - 1:
            progress(stage="Reading monthly observations", done=i+1, total=len(frames), detail=frame["periodStart"])
    return measured, supported


def _percentiles(data, quantiles=(.5,)):
    """Linear order statistics without a separate Python loop over each pixel."""
    values = np.sort(data, axis=0)
    count = np.isfinite(values).sum(axis=0)
    columns = np.arange(values.shape[1])
    for q in quantiles:
        pos = np.maximum(0, count - 1) * q
        lo, hi = np.floor(pos).astype(int), np.ceil(pos).astype(int)
        a = values[lo, columns]
        yield a + (values[hi, columns] - a) * (pos - lo).astype(np.float32)


def annual(months, previous_december):
    if len(months) != 12:
        raise ValueError("Annual maps require a complete calendar year.")
    summer = months[6:9]
    winter = np.vstack((previous_december, months[:2]))
    count = np.isfinite(months).sum(axis=0)
    enough = (count >= 9) & (np.isfinite(summer).sum(axis=0) >= 2) & (np.isfinite(winter).sum(axis=0) >= 2)
    low, middle, high = _percentiles(months, (.1, .5, .9))
    dry, wet = next(_percentiles(summer)), next(_percentiles(winter))
    result = {"annual": middle, "amplitude": high - low, "summer": dry, "winter": wet, "contrast": wet - dry}
    return {**{k: np.where(enough, v, np.nan) for k, v in result.items()},
            "quality": (count * 100 / 12).astype(np.float32)}


def theil_sen(values, years):
    """Median annual pairwise slope, converted to a per-decade change."""
    result = np.full(values.shape[1], np.nan, np.float32)
    before, after = np.triu_indices(len(values), 1)
    if len(values) < 8:
        return result
    dt = (years[after] - years[before]).astype(np.float32)[:, None]
    for i in range(0, values.shape[1], 16384):
        part = values[:, i:i+16384]
        slopes = (part[after] - part[before]) * 10 / dt
        result[i:i+16384] = np.where(np.isfinite(part).sum(axis=0) >= 8, next(_percentiles(slopes)), np.nan)
    return result


def _publish(writer, base, grid, cells, layers, key, year, rows, *, fire_id=None):
    if not np.isfinite(rows[0]).any():
        return
    title, unit, palette, note = SPECS[key]
    layer_id = "eco-" + key
    fingerprint = sha256(METHOD.encode())
    for row in rows:
        fingerprint.update(row.astype(np.float32, copy=False).tobytes())
    asset = f"{layer_id}-{year}-{fingerprint.hexdigest()[:16]}"
    date = f"{year}-12-31"
    image = np.full((len(rows), grid["height"] * grid["width"]), NODATA, np.float32)
    for band, values in zip(image, rows):
        band[cells] = np.where(np.isfinite(values), values, NODATA)
    names = [title, title + " including supported estimates"][:len(rows)]
    ds = make_raster(grid["bounds"], image.reshape(len(rows), grid["height"], grid["width"]),
                     names=names, units=[unit] * len(rows))
    ds.SetMetadata({"METHOD": METHOD, "PERIOD_END": date, "PRIMARY": "observed calibrated months"})
    info = {"captured": date, "periodStart": f"{year}-01-01", "periodEnd": date, "interval": "year",
            "label": str(year), "coverage": round(100 * np.isfinite(rows[0]).mean(), 2)}
    if fire_id:
        info["fireId"] = fire_id
    saved = writer.asset(asset)
    if saved and not (writer.target.parent / saved["values"]["path"]).is_file():
        repaired = keep_values(writer.target, asset, ds)
        if repaired["path"] != saved["values"]["path"]:
            raise ValueError(f"Unable to reconstruct the missing analysis file for {asset}.")
    frame = pack_raster(writer, asset, ds, info, base["bounds"], 12, palette=palette)
    if len(rows) == 2:
        note += " Band one uses observed months. Band two includes supported estimates for comparison."
    if key not in layers:
        layers[key] = layer(layer_id, title, GROUP_VEGETATION, "event", [], SOURCE, LINK,
                            note=note, resolution=30, legend=ramp_legend(palette), unit=unit)
    layers[key]["frames"].append(frame)


def _annual_maps(months, dates, disturbances, publish, progress):
    years = np.array(sorted({int(d[:4]) for d in dates if d.endswith("-12")}))
    history = np.full((2, len(years), months[0].shape[1]), np.nan, np.float32)
    for iy, year in enumerate(years):
        year = int(year)
        start = dates.index(f"{year}-01")
        if dates[start:start+12] != [f"{year}-{m:02}" for m in range(1, 13)]:
            raise ValueError(f"Non-consecutive months in {year}.")
        metrics = []
        for j, data in enumerate(months):
            dec = data[start-1] if start else np.full(data.shape[1], np.nan, np.float32)
            item = annual(data[start:start+12], dec)
            history[j, iy] = item["annual"]
            if iy >= 2:
                window = history[j, iy-2:iy+1]
                burn = np.zeros(len(dec), bool)
                for event_year, indices in disturbances:
                    if year - 2 <= event_year <= year:
                        burn[indices] = True
                item["median"] = np.where(burn, np.nan, np.median(window, axis=0))
                item["stability"] = np.where(burn, np.nan, window.std(axis=0))
            metrics.append(item)
        for key in metrics[0]:
            publish(key, year, [m[key] for m in metrics])
        progress(stage="Mapping annual vegetation", done=iy+1, total=len(years), detail=str(year))
    if len(years) >= 8:
        publish("trend", int(years[-1]), [theil_sen(data, years) for data in history])

def _sensitivity(root, layers, cells, publish):
    """Reuse the two independent medians in the annual rasters, including on upgrade."""
    for frame in layers["annual"]["frames"]:
        with open_local(root, frame["values"]) as ds:
            observed, supported = ds.ReadAsArray(band_list=[1, 2]).reshape(2, -1)[:, cells]
        valid = (observed >= -1) & (observed <= 1) & (supported >= -1) & (supported <= 1)
        publish("sensitivity", int(frame["captured"][:4]), [np.where(valid, supported - observed, np.nan)])


def _footprints(features, grid, cells):
    for feature in features:
        properties = feature["properties"]
        if not properties.get("start") or feature["geometry"]["type"] not in ("Polygon", "MultiPolygon"):
            continue
        shape = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(feature["geometry"])), 4326, ANALYSIS_CRS)
        mask = cutline_mask(shape, grid["bounds"], grid["width"], grid["height"])
        yield properties, shape, np.flatnonzero(mask.ravel()[cells])


def _terrain(paths, grid, cells):
    if not paths:
        return None
    with gdal.BuildVRT("", [str(p) for p in paths], srcNodata=NODATA, VRTNodata=NODATA) as tiles:
        with gdal.Warp("", tiles, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=grid["bounds"],
                       width=grid["width"], height=grid["height"], outputType=gdal.GDT_Float32,
                       resampleAlg="average", dstNodata=NODATA) as raster:
            height = raster.ReadAsArray()
    height[(height < -100) | (height > 4000)] = np.nan
    south, east = np.gradient(height, 30)
    slope = np.arctan(np.hypot(south, east))
    # Weighted aspect avoids a discontinuity at north and unstable azimuths on flats.
    azimuth = np.arctan2(-east, south)
    return np.column_stack([value.ravel()[cells] for value in
                            (height / 200, np.degrees(slope) / 12,
                             np.sin(slope) * np.cos(azimuth) * 2, np.sin(slope) * np.sin(azimuth) * 2)])


def baseline(values, keys, ignition):
    """Match like calendar months in the preceding 60 months with at least three observed years."""
    first = f"{int(ignition[:4]) - 5}-{ignition[5:7]}"
    result = np.full((12, values.shape[1]), np.nan, np.float32)
    for month in range(12):
        indices = [i for i, d in enumerate(keys) if first <= d < ignition and int(d[5:7]) == month + 1]
        if len(indices) >= 3:
            sample = values[indices]
            median = next(_percentiles(sample))
            result[month] = np.where(np.isfinite(sample).sum(axis=0) >= 3, median, np.nan)
    return result


def _pairs(values, keys, ignition, terrain, shape, grid, cells, counts, affected, cover=None):
    """Nearest unaffected analogues with replacement, under a pre-event similarity limit."""
    ring = shape.Buffer(2000).Difference(shape.Buffer(60))
    neighbors = cutline_mask(ring, grid["bounds"], grid["width"], grid["height"]).ravel()[cells]
    candidates = np.flatnonzero(neighbors & (counts == 0))
    targets = affected[counts[affected] == 1]
    pool = np.concatenate((targets, candidates))
    normal = baseline(values[:, pool], keys, ignition)
    summer = next(_percentiles(normal[6:9]))
    winter = next(_percentiles(normal[[11, 0, 1]]))
    metrics = np.column_stack((terrain[pool], summer / .07, winter / .07, next(_percentiles(normal)) / .05))
    valid = (np.isfinite(metrics).all(axis=1) & (np.isfinite(normal).sum(axis=0) >= 9)
             & (np.isfinite(normal[6:9]).sum(axis=0) >= 2) & (np.isfinite(normal[[11, 0, 1]]).sum(axis=0) >= 2))
    if cover is not None:
        # Broad pre-fire land use must agree. Distinct category codes are outside the search radius.
        metrics = np.column_stack((metrics, cover[pool] * 3))
    n = len(targets)
    source = np.flatnonzero(valid[n:]) + n
    query = np.flatnonzero(valid[:n])
    if not len(source) or not len(query):
        return targets[:0], candidates[:0]
    distance, index = cKDTree(metrics[source]).query(metrics[query], distance_upper_bound=1.6)
    supported = np.isfinite(distance)
    return pool[query[supported]], pool[source[index[supported]]]


def _mean(values):
    valid = np.isfinite(values)
    return float(np.mean(values[valid], dtype=np.float64)) if valid.any() else None


def _rounded(value, decimals=4):
    return round(float(value), decimals) if value is not None and np.isfinite(value) else None


def recover(values, controls, keys, ignition, publish):
    """For each month, compare observed NDVI with the same-season, weather-adjusted baseline."""
    normal = baseline(values, keys, ignition)
    reference = baseline(controls, keys, ignition) if controls is not None else None
    records, annual_rows, consecutive, recovered = [], {}, 0, None
    for i, date in enumerate(keys):
        month = int(date[5:7]) - 1
        actual = values[i]
        expected = normal[month]
        record = {"control": None, "expected": None, "recovery": None, "pairedCoverage": None}
        if controls is not None and date != ignition:
            record["control"] = _rounded(_mean(controls[i]))
            expected = expected + controls[i] - reference[month]
        if date > ignition and len(actual):
            # Ratios over very low or nonvegetated baselines are unstable.
            ok = np.isfinite(actual) & np.isfinite(expected) & (expected >= .1)
            ratio = np.full_like(actual, np.nan)
            np.divide(actual * 100, expected, out=ratio, where=ok)
            fraction = float(ok.mean())
            record["pairedCoverage"] = round(100 * fraction, 2)
            if fraction >= .7:
                record["expected"] = _rounded(_mean(expected[ok]))
                record["recovery"] = _rounded(100 * _mean(actual[ok]) / _mean(expected[ok]), 2)
            if date[:4] > ignition[:4]:
                annual_rows.setdefault(date[:4], []).append(ratio)
        records.append(record)
    for year, rows in annual_rows.items():
        if len(rows) < 12:
            continue
        ratios = np.stack(rows)
        enough = ((np.isfinite(ratios).sum(axis=0) >= 9)
                  & (np.isfinite(ratios[6:9]).sum(axis=0) >= 2)
                  & (np.isfinite(ratios[[0, 1, 11]]).sum(axis=0) >= 2))
        summary = np.where(enough, next(_percentiles(ratios)), np.nan)
        if publish is not None:
            publish(int(year), summary)
        strong = float(enough.mean()) >= .7 and float(np.median(summary[enough])) >= 90
        consecutive = consecutive + 1 if strong else 0
        if consecutive == 2 and recovered is None:
            recovered = int(year)
    return records, recovered


def _cache_masks(root, cells, fire_id, burned, matched, controls):
    if not re.fullmatch(r"[a-z0-9-]+", fire_id):
        raise ValueError("Invalid local fire identifier.")
    arrays = {key: cells[idx].astype(np.int32) for key, idx in
              (("burned", burned), ("matched", matched), ("control", controls))}
    digest = sha256()
    for key, data in arrays.items():
        digest.update(key.encode())
        digest.update(data.tobytes())
    file = root / FOLDER / f"{fire_id}-{digest.hexdigest()[:16]}.npz"
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        temporary = file.with_suffix(".tmp")
        with temporary.open("wb") as stream:
            np.savez_compressed(stream, **arrays)
        temporary.replace(file)
    return file.relative_to(root).as_posix()


def _fire_maps(root, events, grid, cells, months, dates, terrain, publish, progress, detailed, land):
    counts = np.zeros(len(cells), np.uint16)
    for _, _, affected in events:
        counts[affected] += 1
    results = {}
    for number, (props, shape, affected) in enumerate(events, 1):
        fire_id = props["id"]
        start = props["start"]
        ignition = start[:7]
        notes = ["Ignition month excluded. Baselines require three of the preceding five years per calendar month."]
        matched = controls = affected[:0]
        if props.get("datePrecision") != "day":
            notes.append("Satellite detection date. The exact ignition day is uncertain.")
        if len(affected) < 100:
            notes.append("Small fire. Mixed pixels and perimeter accuracy have a larger effect.")
        if int(start[:4]) < int(dates[0][:4]) + 3:
            notes.append("Insufficient pre-fire years for standard recovery.")
        repeated = int((counts[affected] > 1).sum())
        if repeated:
            notes.append(f"{repeated:,} repeat-burn cells excluded from recovery.")
        if fire_id == ALHAMA:
            notes.append("The mapped fire extends beyond the study area. The first local height survey followed the fire.")
        if fire_id in detailed and terrain is not None:
            cover = _land_classes(root, land, start, grid, cells)
            matched, controls = _pairs(months[0], dates, ignition, terrain, shape, grid, cells, counts, affected, cover)
            if len(matched):
                codes = np.full(len(cells), np.nan, np.float32)
                codes[controls] = 1
                codes[affected] = 2
                publish("controls", int(start[:4]), [codes], fire_id=fire_id)
                notes.append("Matched by pre-fire seasonal NDVI, elevation, slope and aspect within 2 km. "
                             + ("Pre-fire land use included." if cover is not None else "No compatible pre-fire land-use map."))
        if not len(matched):
            notes.append("Own seasonal history only. No matched reference adjustment.")
        elif len(matched) < .7 * len(affected):
            notes.append("Matched cells cover under 70% of the fire. Interpret results for that subset only.")
        analyzed = matched if len(matched) else affected[counts[affected] == 1]
        def output(year, values):
            raster = np.full(len(cells), np.nan, np.float32)
            raster[analyzed] = values
            publish("recovery", year, [raster], fire_id=fire_id)
        adjusted, year = recover(months[0][:, analyzed], months[0][:, controls] if len(controls) else None,
                                 dates, ignition, output if len(matched) else None)
        series = []
        for i, date in enumerate(dates):
            direct = months[0][i, affected]
            complete = months[1][i, affected]
            series.append({"date": date, "ndvi": _rounded(_mean(direct)) if date != ignition else None,
                           "includingEstimates": _rounded(_mean(complete)) if date != ignition else None,
                           "coverage": round(100 * float(np.isfinite(direct).mean()), 2) if len(direct) else 0,
                           "matchedNDVI": _rounded(_mean(months[0][i, analyzed])) if date != ignition else None,
                           **adjusted[i]})
        results[fire_id] = {"start": start, "name": props["name"], "pilot": fire_id in detailed,
                            "cells": int(len(affected)), "matchedCells": int(len(matched)),
                            "controlCells": int(len(np.unique(controls))), "notes": notes,
                            "masks": _cache_masks(root, cells, fire_id, affected, matched, controls),
                            "recoveredYear": year, "series": series}
        progress(stage="Comparing fire histories", done=number, total=len(events), detail=props["name"])
    return results

def _land_classes(root, land, start, grid, cells):
    """Broad pre-fire land use codes from the dated Andalusian MUCVA25 surveys."""
    records = [f for f in land if f["captured"][:4] < start[:4]]
    if not records:
        return None
    values = max(records, key=lambda x: x["captured"])["values"]
    file = (root / values["path"]).resolve()
    field = values["column"].removeprefix("DES_")
    if (not file.is_relative_to(root / "values") or not file.is_file()
            or file.suffix != ".gpkg" or not re.fullmatch("UC[0-9]{2}", field)):
        return None
    with ogr.Open(str(file)) as vector:
        source = vector.GetLayerByName(values["table"])
        if source is None or source.GetLayerDefn().GetFieldIndex(field) < 0:
            return None
        image = make_raster(grid["bounds"], np.zeros_like(grid["mask"], np.float32))
        gdal.RasterizeLayer(image, [1], source, options=["ATTRIBUTE=" + field])
        return image.ReadAsArray().ravel()[cells] // 100


def _prune(writer, layers, root, previous, fires):
    """Only retire versioned products from this writer after a successful publication."""
    keep = {f["asset"] for item in layers.values() for f in item["frames"]}
    folder = root / "values" / writer.target.stem
    files, retired = set(), []
    for key, raw in writer.db.execute("SELECT id,spec FROM assets"):
        if key in keep or not re.fullmatch(r"eco-[a-z]+-\d{4}-[a-f0-9]{16}", key):
            continue
        file = root / json.loads(raw)["values"]["path"]
        if file.resolve() == file and file.parent == folder and re.fullmatch(key + r"-[a-f0-9]{16}\.tif", file.name):
            files.add(file)
            retired.append((key,))
    with writer.db:
        writer.db.executemany("DELETE FROM tiles WHERE asset=?", retired)
        writer.db.executemany("DELETE FROM assets WHERE id=?", retired)
        writer.db.execute("DELETE FROM progress WHERE job='eco-dynamics'")
    current = {row["masks"] for row in fires.values()}
    for old in previous.get("fires", {}).values():
        if old.get("masks") and old["masks"] not in current:
            file = root / old["masks"]
            if file.resolve() == file and file.parent == root / FOLDER and re.fullmatch(r"[a-z0-9-]+-[a-f0-9]{16}\.npz", file.name):
                files.add(file)
    for file in files:
        file.unlink(missing_ok=True)
    from housekeeping import _compact_if_needed
    _compact_if_needed(writer.db, writer.target)


def build(root, progress, *, pilots=None):
    """Build the current study boundary. Additional detail areas can be requested by fire ID."""
    root = Path(root).resolve()
    target = root / ARCHIVE
    with preparation_lock(target):
        previous = read_manifest(target) if target.is_file() else {}
        base = read_manifest(root / archive_name("monthly"))
        if not base.get("monthlyRelease") or base["boundary"] != read_manifest(root / "andarax.sqlite")["boundary"]:
            raise ValueError("Build monthly NDVI for the current study area first.")
        frames = base["layers"][0]["frames"]
        dates = [frame["periodStart"][:7] for frame in frames]
        catalog = wildfire_payload(root, base)
        grid = approved_grid(base)
        cells = np.flatnonzero(grid["mask"])
        events = list(_footprints(catalog["features"], grid, cells))
        selected = set(PILOTS).union(pilots or (), previous.get("pilots", ()))
        if set(pilots or ()) - {f["id"] for f, _, _ in events}:
            raise ValueError("Choose a mapped fire with a date and perimeter.")
        paths = sorted((area(root)[1] / "heights").glob("5-*.tif"))
        land = []
        for region in ("andarax", "al20"):
            if (root / f"{region}.sqlite").is_file():
                land = next((item["frames"] for item in read_manifest(root / f"{region}.sqlite")["layers"]
                             if item["id"] == "land-cover"), [])
                if land:
                    break
        annual_key = signature([METHOD, base["revision"], catalog["revision"]])
        primary = signature([annual_key, sorted(selected), [(p.name, p.stat().st_mtime_ns) for p in paths], land])
        key = signature([primary, "gap-sensitivity-v1"])

        def rasters_present(items):
            return all((root / f["values"]["path"]).is_file() for item in items for f in item["frames"])

        intact = (previous and rasters_present(previous["layers"])
                  and all((root / row["masks"]).is_file() for row in previous["fires"].values()))
        if intact and previous["revision"] == key:
            progress(stage="Vegetation and fire histories already current", done=1, total=1)
            return previous
        upgrade = intact and previous["revision"] == primary
        if not upgrade:
            observations = _observations(root, frames, grid, cells, progress)
        with ArchiveWriter(target, append=target.exists(), resume=True) as writer:
            layers = writer.checkpoint("eco-dynamics", annual_key) or {}
            if upgrade:
                layers = {item["id"].removeprefix("eco-"): item for item in previous["layers"]}
            elif not layers and previous.get("annualRevision") == annual_key:
                layers = {item["id"].removeprefix("eco-"): item for item in previous["layers"]
                          if item["id"] not in ("eco-recovery", "eco-controls")}
            if not rasters_present(layers.values()):
                layers = {}
            publish = partial(_publish, writer, base, grid, cells, layers)
            if not layers:
                disturbances = [(int(f["start"][:4]), idx) for f, _, idx in events]
                _annual_maps(observations, dates, disturbances, publish, progress)
                writer.checkpoint("eco-dynamics", annual_key, layers)
            if "sensitivity" not in layers:
                progress(stage="Comparing annual observed and supported medians", done=0, total=1)
                _sensitivity(root, layers, cells, publish)
            if upgrade:
                fires = previous["fires"]
            else:
                progress(stage="Aligning local IGN elevation for fire references", done=0, total=1)
                terrain = _terrain(paths, grid, cells)
                fires = _fire_maps(root, events, grid, cells, observations, dates, terrain, publish, progress, selected, land)
            if read_manifest(root / archive_name("monthly"))["revision"] != base["revision"]:
                raise ValueError("Monthly NDVI changed during processing. Resume with the new observations.")
            manifest = {k: base[k] for k in ("boundary", "bounds", "start", "end", "coverage")}
            manifest.update(monthlyRevision=base["revision"], title="Andarax vegetation and wildfire recovery", base="eco-annual", revision=key,
                            annualRevision=annual_key, sourceRevision=base["revision"], method=METHOD,
                            preparedAt=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            layers=list(layers.values()), fires=fires, pilots=sorted(selected))
            writer.publish(manifest)
            if writer.append:
                try:
                    _prune(writer, layers, root, previous, fires)
                except (OSError, sqlite3.Error, ValueError, KeyError) as error:
                    print(f"Vegetation cleanup deferred. {error}", flush=True)
        progress(stage="Vegetation and fire histories ready", done=1, total=1)
        return manifest


if __name__ == "__main__":
    build(data_directory(), lambda **kw: print(*kw.values(), flush=True))
