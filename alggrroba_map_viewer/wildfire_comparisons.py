"""Build observed before, after, and NDVI change maps for documented fire perimeters."""

from datetime import date, timedelta
from functools import lru_cache, partial
import json

import numpy as np
from osgeo import ogr

from alhama import frame, layer
from geodata import ANALYSIS_CRS, NDVI, NODATA, cutline_mask, lonlat_bounds, make_raster, pack_raster, ramp_legend, subset_grid, transform_geometry
from import_products import GROUP_VEGETATION
from landsat_gap_screen import PublicAssetSigner
from landsat_history import MAX_ZOOM, SOURCE, SOURCE_URL, archive_writer, catalog, crop_folder, scene_ndvi, source_info
from ndvi_extras import with_extra_observations
from ndvi_fill import observations
from ndvi_observations import from_saved, signature
from ndvi_reconstruction import valid
from satellite_progress import log_message
from wildfire_catalog import ALHAMA, TERQUE
from wildfire_data import COMPARISONS, COMPARISON_LAYER
from wildfire_data import COMPARISON_WINDOW as WINDOW

VERSION = "wildfire-ndvi-observed-v2"
SENTINEL = "Copernicus Sentinel-2 L2A"
CHANGE = [(-.6, "#8c302c"), (-.3, "#cc6440"), (-.1, "#ebbc8e"), (0, "#f5eded"),
          (.1, "#becf99"), (.3, "#6b9b69"), (.6, "#225f4c")]
MIN_PAIRED = .1
TARGET_PAIRED = .65
PILOTS = {TERQUE: ("2019-07-10", "2019-07-18"), ALHAMA: ("2014-03-23", "2014-04-08")}


def on_year(day, year):
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)


def fire_grid(grid, feature):
    shape = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(feature["geometry"])), 4326, ANALYSIS_CRS)
    mask = grid["mask"] & cutline_mask(shape, grid["bounds"], grid["width"], grid["height"])
    result = subset_grid(grid, mask)
    if result:
        indices, clip = result
        return {**clip, "slices": indices}
    return None


class Observations:
    def __init__(self, root, base, grid):
        self.root, self.base = root, base
        combined = with_extra_observations(root, base)
        self.saved = observations(combined)
        self.revision = combined["revision"]
        self.saved_by_asset = {item["asset"]: item for item in self.saved}
        self.landsat = partial(scene_ndvi, folder=crop_folder(root, base), grid=grid, signer=PublicAssetSigner())
        self.cached_catalog = lru_cache(maxsize=18)(self.year_catalog)

    def year_catalog(self, year):
        return catalog(self.root, self.base, date(year, 1, 1), min(date(year, 12, 31), date.today()))

    def candidates(self, first, last, source):
        if first > last:
            return []
        if source == "sentinel":
            return [{"id": item["asset"], "date": item["captured"], "source": source, "platform": "sentinel-2",
                     "datetime": next(iter(item.get("acquisitionTimestamps") or (item["captured"],))),
                     "sourceIds": item.get("sourceIds", []), "sourceTimestamps": item.get("acquisitionTimestamps", []),
                     "revision": item["values"]["path"]}
                    for item in self.saved if str(first) <= item["captured"] <= str(last)]
        return [{**scene, "source": "landsat"}
                for year in range(first.year, last.year + 1) for scene in self.cached_catalog(year)
                if str(first) <= scene["date"] <= str(last)
                and (source == "landsat" or scene["platform"] == source)]

    def read(self, scene, clip):
        if scene["source"] == "sentinel":
            # Use the same aligned 30 m cells and the same clear-subpixel rule on just this footprint.
            return from_saved(self.root, self.saved_by_asset[scene["id"]], clip)
        return self.landsat(scene)[clip["slices"]]


def ordered(scenes, target):
    return sorted(scenes, key=lambda item: (abs((date.fromisoformat(item["date"]) - target).days),
                                            item["id"]))


def useful(source, candidates, clip, *, limit=3):
    kept = []
    mask = clip["mask"]
    cells = int(mask.sum())
    for item in candidates:
        raster = source.read(item, clip)
        supported = valid(raster) & mask
        fraction = int(supported.sum()) / cells
        if fraction >= MIN_PAIRED:
            kept.append((item, raster, supported, fraction))
        if len(kept) == limit:
            break
    return kept


def choose_pair(source, props, clip):
    mask = clip["mask"]
    start = date.fromisoformat(props["start"])
    last = max(start, date.fromisoformat(props["end"] or props["mapped"] or props["start"]))
    left = start - timedelta(days=WINDOW)
    right = min(last + timedelta(days=WINDOW), date.today())
    if props["id"] in PILOTS:
        before_day, after_day = map(date.fromisoformat, PILOTS[props["id"]])
        provider = "sentinel" if props["id"] == TERQUE else "landsat-8"
        before_scenes = source.candidates(before_day, before_day, provider)
        after_scenes = source.candidates(after_day, after_day, provider)
        if props["id"] == ALHAMA:
            before_scenes = [item for item in before_scenes if "_200034_" in item["id"]]
            after_scenes = [item for item in after_scenes if "_200034_" in item["id"]]
        before = useful(source, before_scenes, clip, limit=1)
        after = useful(source, after_scenes, clip, limit=1)
        if before and after and paired_fraction(before[0], after[0], mask) >= MIN_PAIRED:
            return before[0], after[0], True

    winner = None
    denominator = int(mask.sum())
    providers = ("sentinel", "landsat") if start.year >= 2017 else ("landsat",)
    for provider in providers:
        pre = source.candidates(left, start - timedelta(days=1), provider)
        post = source.candidates(last + timedelta(days=1), right, provider)
        for platform in sorted({item["platform"] for item in pre} & {item["platform"] for item in post}):
            previous = useful(source, ordered([item for item in pre if item["platform"] == platform], start), clip)
            following = useful(source, ordered([item for item in post if item["platform"] == platform], last), clip)
            for before in previous:
                for after in following:
                    paired = int((before[2] & after[2]).sum()) / denominator
                    if paired >= TARGET_PAIRED:
                        return before, after, False
                    if paired >= MIN_PAIRED and (winner is None or paired > winner[0]):
                        winner = (paired, before, after)
    return (winner[1], winner[2], False) if winner else None


def paired_fraction(before, after, mask):
    return int((before[2] & after[2]).sum()) / int(mask.sum())


def recovery_dates(source, before, after, clip):
    day = date.fromisoformat(after[0]["date"])
    high = date.today()
    offsets = (1, 3, 5)
    kind = "sentinel" if before[0]["source"] == "sentinel" else before[0]["platform"]
    for offset in offsets:
        target = on_year(day, day.year + offset)
        if target > high:
            continue
        options = ordered(source.candidates(target - timedelta(days=21), min(target + timedelta(days=21), high), kind), target)
        for later in useful(source, options, clip):
            if paired_fraction(before, later, clip["mask"]) >= MIN_PAIRED:
                yield f"{offset}-year follow-up", later
                break


def build_maps(writer, props, clip, before, after, label, *, asset_prefix="wildfire-ndvi"):
    first, a, ax, coverage_a = before
    last, b, bx, coverage_b = after
    support = ax & bx
    delta = np.where(support, b - a, NODATA).astype(np.float32)
    masks = (ax, bx, support)
    bounds = lonlat_bounds(clip["bounds"])
    source = SENTINEL if first["source"] == "sentinel" else SOURCE
    key = signature([VERSION, props["eventRevision"], first.get("revision", first["id"]), last.get("revision", last["id"])])
    maps = {}
    average = float(delta[support].mean())
    for name, array, mask, evidence, palette in zip(
            ("before", "after", "change"), (a, b, delta), masks, (first, last, last), (NDVI, NDVI, CHANGE), strict=True):
        asset = f"{asset_prefix}-{name}-{key}"
        if cached := writer.asset(asset):
            maps[name] = cached
            continue
        if name == "change":
            dataset = make_raster(clip["bounds"], array, names=["NDVI after minus before"], units=["NDVI"])
        else:
            dataset = make_raster(clip["bounds"], np.where(mask, array, NODATA), names=["NDVI"], units=["NDVI"])
        dataset.SetMetadata({"METHOD": VERSION, "BEFORE_DATE": first["date"], "AFTER_DATE": last["date"],
                             "BEFORE_SOURCE": ",".join(first.get("sourceIds", [first["id"]])),
                             "AFTER_SOURCE": ",".join(last.get("sourceIds", [last["id"]])),
                             "BEFORE_ACQUIRED": first["datetime"], "AFTER_ACQUIRED": last["datetime"],
                             "AREA": props["id"]})
        acquisitions = [first, last] if name == "change" else [evidence]
        spec = frame(evidence["date"], label=name.capitalize(), dataSource=source,
                     sourceDates=[item["date"] for item in acquisitions],
                     acquisitions=[source_info(item) | {"sourceIds": item.get("sourceIds", [item["id"]]),
                                                       "sourceTimestamps": item.get("sourceTimestamps", [item["datetime"]])}
                                   for item in acquisitions],
                     coverage=round(100 * int(mask.sum()) / int(clip["mask"].sum()), 2))
        maps[name] = pack_raster(writer, asset, dataset, spec, bounds, MAX_ZOOM, palette=palette)
    return {"id": key, "label": label, "source": source, "frames": maps, "meanChange": round(average, 4),
            "pairedCells": int(support.sum()), "areaCells": int(clip["mask"].sum()),
            "pairedPercent": round(100 * paired_fraction(before, after, clip["mask"]), 2),
            "beforePercent": round(100 * coverage_a, 2), "afterPercent": round(100 * coverage_b, 2)}


def build_comparisons(root, base, grid, fires, progress, *, pilots_only=False):
    footprints = [entry for entry in fires if entry["geometry"]["type"] != "Point" and entry["properties"]["start"]]
    footprints.sort(key=lambda entry: (list(PILOTS).index(entry["id"]) if entry["id"] in PILOTS else 2, entry["id"]))
    if pilots_only:
        footprints = [entry for entry in footprints if entry["id"] in PILOTS]
    comparisons = {}
    by_id = {entry["id"]: entry["properties"] for entry in fires}
    with archive_writer(root / COMPARISONS) as writer:
        source = Observations(root, base, grid)
        path = root / COMPARISONS
        if path.is_file():
            from archive import read_manifest

            previous = read_manifest(path)
            if previous.get("boundary") == base["boundary"]:
                comparisons.update({key: value for key, value in previous["comparisons"].items() if key in by_id
                                    and value["eventRevision"] == by_id[key]["eventRevision"]})
        for index, entry in enumerate(footprints, 1):
            props = entry["properties"]
            key = props["id"]
            progress(stage="Comparing clear before and after images", done=index - 1, total=len(footprints), detail=props["name"])
            today = date.today()
            recent = (today - date.fromisoformat(props["start"])).days <= WINDOW * 2
            checkpoint = signature([VERSION, props["eventRevision"], source.revision,
                                    str(today) if recent else today.year, pilots_only])
            previous = comparisons.get(key)
            if previous and (pilots_only and previous.get("complete") or previous.get("checkpoint") == checkpoint):
                continue
            if saved := writer.checkpoint("wildfire-comparison", checkpoint):
                comparisons[key] = saved
                continue
            clip = fire_grid(grid, entry)
            result = {"eventRevision": props["eventRevision"], "options": [], "complete": not pilots_only,
                      "checkpoint": checkpoint}
            pair = choose_pair(source, props, clip) if clip else None
            if pair:
                before, after, requested = pair
                options = result["options"]
                options.append(build_maps(writer, props, clip, before, after, "First post-fire comparison"))
                result["requestedPilotDates"] = requested
                if not pilots_only:
                    for label, later in recovery_dates(source, before, after, clip):
                        options.append(build_maps(writer, props, clip, before, later, label))
                summary = options[0]
                log_message(f"{props['name']} · {before[0]['date']} to {after[0]['date']} · "
                            f"{summary['pairedPercent']:.1f}% paired · mean NDVI change {summary['meanChange']:+.3f}.")
            else:
                result["reason"] = "No same-sensor pair with enough jointly clear pixels within 45 days of the event."
                log_message(f"{props['name']} · no supported before and after comparison.")
            writer.checkpoint("wildfire-comparison", checkpoint, result)
            comparisons[key] = result
        entries = {item["asset"]: item for result in comparisons.values()
                   for option in result["options"] for item in option["frames"].values()}
        product = layer(COMPARISON_LAYER, "Wildfire NDVI", GROUP_VEGETATION, "satellite", list(entries.values()),
                        "USGS Landsat and Copernicus Sentinel-2", SOURCE_URL, resolution=30, legend=ramp_legend(CHANGE, "NDVI change"))
        writer.publish({"title": "Andarax wildfire comparisons", "layers": [product], "base": COMPARISON_LAYER,
                        "boundary": base["boundary"], "bounds": base["bounds"], "coverage": [],
                        "start": min((item["captured"] for item in entries.values()), default=base["start"]),
                        "end": max((item["captured"] for item in entries.values()), default=base["end"]),
                        "comparisons": comparisons, "revision": signature([VERSION, comparisons])})
    return comparisons
