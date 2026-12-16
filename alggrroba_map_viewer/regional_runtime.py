"""Read-only selection views over the original archive and independent regional products."""
from bisect import bisect_left, bisect_right
from collections import defaultdict, OrderedDict
from threading import Lock
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re

from archive import STUDY_AREA, read_record, readonly
from ndvi_series import archive_name, MONTHLY_LAYER

INDEX = Path(__file__).parent / "src" / "study-boundaries.json"
ITEMS = {item["id"]: {k: item[k] for k in ("id", "name", "area", "overlap", "proposed")}
         for item in json.loads(INDEX.read_bytes())["municipalities"]}
PILOT = ["34010404013", "34010404088"]
APPROVED = [key for key, row in ITEMS.items() if row["proposed"]]
REGIONAL_ASSET = re.compile(r"rg-([0-9a-f]{1,32})-([a-z]+)-(\d{4}-\d\d-\d\d)")


def checked(ids):
    if (not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in ITEMS for i in ids)
            or len(ids) != len(set(ids))):
        raise ValueError("Select one or more municipalities in Study area.")
    return sorted(ids)


def selection_key(ids):
    return format(sum(1 << n for n, code in enumerate(ITEMS) if code in ids), "x")


def decode(key):
    mask = int(key, 16)
    if not mask or mask.bit_length() > len(ITEMS):
        raise ValueError("Invalid municipality selection.")
    return [code for n, code in enumerate(ITEMS) if (mask >> n) & 1]


def active(root):
    current = read_record(root / STUDY_AREA).get("selection")
    return [code for code in (APPROVED if current is None else current) if code in ITEMS]


def products(root, ids):
    if not (root / "regional" / "ndvi").exists():
        return []
    import regional_ndvi
    return regional_ndvi.products(root, ids)


def rain_status(root):
    import regional_rain
    return regional_rain.status(root) or {}


@lru_cache(maxsize=1)
def _mesh(root):
    from eco_api import worker
    return worker(root, "regional-display", {})


def _satellite_index(blocks, layer, extensions, product):
    """Index the published blocks once for both the tile mosaic and the original timeline."""
    monthly = product == "monthly"
    counts = {}
    for frame in (layer or {}).get("frames", ()):
        if extensions:
            day = frame["captured"][:7] if monthly else frame["captured"]
            frame["regionalCoverage"] = counts.setdefault(day, dict(
                total=len(extensions), checked=0, withData=0, provisional=0, retained=0))
        else:
            frame.pop("regionalCoverage", None)
    timeline = sorted(counts)
    municipalities = defaultdict(list)
    for block in blocks:
        municipalities[block["id"]].append(block)

    table = defaultdict(list)
    months = {}
    for code, parts in municipalities.items():
        # A municipality can have several mainland blocks and a separate island.
        # A single block can contribute pixels, but all blocks must be checked.
        checked = None
        usable, provisional, retained = set(), set(), set()
        for part in parts:
            manifest = part["manifest"]
            published = manifest["layers"][0]
            dates = set()
            for frame in published["frames"]:
                day = frame["captured"][:7] if monthly else frame["captured"]
                table[day].append((part["path"], frame if monthly else frame["asset"]))
                dates.add(day)
                if product in ("sentinel-2", "ndmi"):
                    if (frame.get("coverage") or 0) > 0:
                        usable.add(day)
                else:
                    quality = frame.get("ndviQuality") or {}
                    if (quality.get("observed") or 0) + (quality.get("estimated") or 0) > 0:
                        usable.add(day)
            if monthly:
                # Interim mosaics can contain isolated months separated by large gaps.
                if manifest.get("monthlyRelease") is False or not part.get("complete", manifest.get("monthlyRelease")):
                    provisional.update(dates)
            else:
                # A detailed import can check an entire interval without finding
                # a usable scene on every date. Only count actual timeline dates.
                for first, last in manifest.get("coverage") or published.get("coverage") or ():
                    dates.update(timeline[bisect_left(timeline, first):bisect_right(timeline, last)])
                retained.update(manifest.get("retainedDates") or ())
            checked = dates if checked is None else checked.intersection(dates)
        if any(len(parts) != part.get("blockCount", len(parts)) for part in parts):
            checked.clear()
        if monthly:
            months[code] = len(checked), bool(checked) and not provisional
        if code in extensions:
            for field, dates in (("checked", checked), ("withData", usable),
                                 ("provisional", provisional), ("retained", retained)):
                for day in dates:
                    if day in counts:
                        counts[day][field] += 1
    return table, months


def attach(root, manifest):
    """Call only AFTER original products have been attached to their own footprint."""
    display = read_record(root / "regional" / "display.json")
    if not display:
        if not (root / STUDY_AREA).is_file():
            return manifest
        display = _mesh(root)
    from regional_fire_data import regional_fire_status
    ids = active(root)
    key = selection_key(ids)
    # Capture the vegetation revision before reading the source snapshots.
    # A release during assembly must still trigger the next viewer refresh.
    from regional_dynamics import read_status as dynamics_status
    dynamics = dynamics_status(root) if ids else None
    fires = regional_fire_status(root)
    if fires.get("available"):
        manifest["wildfires"].update(available=True, regional=fires)
    rainfall = rain_status(root)
    blocks = products(root, ids) if ids else []
    from regional_detail import products as detailed
    from regional_terrain import current
    details = detailed(root, ids)
    versions = sorted(str(block["manifest"]["revision"]) for block in blocks + details)
    revision = sha256(json.dumps([manifest["revision"], key, versions, rainfall.get("revision"),
                                  fires.get("revision")]).encode()).hexdigest()[:24]
    extensions = {code for code in ids if ITEMS[code]["proposed"] and ITEMS[code]["area"] > ITEMS[code]["overlap"]}
    monthly = next((l for l in manifest["layers"] if l["id"] == MONTHLY_LAYER), None)
    table, months = _satellite_index(blocks, monthly, extensions, "monthly")
    municipalities = []
    for item in display["items"]:
        if item["id"] not in ids:
            continue
        count, complete = months.get(item["id"], (0, False))
        municipalities.append(dict(item, regionalMonths=count, complete=complete))
    meta = dict(key=key, ids=ids, pilot=PILOT, terrain=bool(current(root)),
                municipalities=municipalities,
                rainfall=rainfall, liveRain=True, fires=fires, dynamics=dynamics)
    mosaics = {}
    if monthly and blocks:
        for frame in monthly["frames"]:
            date = frame["captured"][:7]
            if date in table:
                for view, spec in [("ndvi", frame), *frame.get("monthlyViews", {}).items()]:
                    asset = f"rg-{key}-{view}-{date}-01"
                    spec["regionalTile"] = asset
                    entries = [(root / archive_name("monthly"), spec["asset"])]
                    for path, part in table[date]:
                        other = part if view == "ndvi" else part.get("monthlyViews", {}).get(view)
                        if other:
                            entries.append((path, other["asset"]))
                    mosaics[asset] = entries
        meta["ndviBlocks"] = len(blocks)
        meta["ndviMonths"] = len(table)
    from ndvi_extras import ARCHIVE, PREFIX
    for product, view, layer_id in [("hls", "hls", "ndvi-3day-hls"), ("sentinel-2", "sentinel", "ndvi"),
                                    ("ndmi", "ndmi", "ndmi")]:
        layer = next((l for l in manifest["layers"] if l["id"] == layer_id), None)
        if not layer:
            continue
        table, _ = _satellite_index((b for b in details if b["source"] == product), layer, extensions, product)
        for frame in layer.get("frames", []):
            if frame["captured"] in table:
                day = frame["captured"]
                asset = f"rg-{key}-{view}-{day}"
                frame["regionalTile"] = asset
                original = archive_name("hls") if product == "hls" else (
                    ARCHIVE if product == "sentinel-2" and frame["asset"].startswith(PREFIX) else "andarax.sqlite")
                mosaics[asset] = [(root / original, frame["asset"]), *table[day]]
    manifest.update(regional=meta, revision=revision)
    if ids:
        from regional_vegetation import attach as vegetation_layers
        vegetation_layers(root, manifest, blocks)
    if (root / "regional" / "structure").exists():
        from regional_structure import attach as structural_layers
        structural_layers(root, manifest)
    if ids:
        from regional_base import attach as base_layers
        base_layers(root, manifest)
    if mosaics:
        # Structural overlays can change the final revision. Bind moisture
        # probes to exactly the release used by the displayed tile mosaic.
        for layer in manifest["layers"]:
            if layer["id"] == "ndmi":
                for frame in layer.get("frames", []):
                    if frame.get("regionalTile") in mosaics:
                        frame["regionalRevision"] = manifest["revision"]
        bounds = {block["path"]: tuple(block["manifest"]["bounds"]) for block in blocks + details
                  if block["manifest"].get("bounds")}
        with _lock:
            _mosaics[root, manifest["revision"]] = (mosaics, bounds)
            _mosaics.move_to_end((root, manifest["revision"]))
            while len(_mosaics) > 8:
                _mosaics.popitem(last=False)
    return manifest


# Tile requests contain only an immutable selection and release, never filesystem paths.
_mosaics = OrderedDict()
_vegetation = OrderedDict()
_lock = Lock()


def remember_vegetation(root, revision, mosaics, bounds):
    with _lock:
        _vegetation[root, revision] = (mosaics, bounds)
        _vegetation.move_to_end((root, revision))
        while len(_vegetation) > 16:
            _vegetation.popitem(last=False)


def mosaic_entries(root, revision, asset, coords=None):
    """Probes and tiles must use the exact same published source assets."""
    with _lock:
        release = _vegetation.get((root, revision)) or _mosaics.get((root, revision))
    if not release:
        return None
    mosaics, bounds = release
    entries = mosaics.get(asset)
    if entries is None or coords is None:
        return entries
    from regional_vegetation import tile_range
    z, x, y = coords
    selected = []
    for path, source in entries:
        if path in bounds:
            west, north, east, south = tile_range(bounds[path], z)
            if not (west <= x <= east and north <= y <= south):
                continue
        selected.append((path, source))
    return selected


def tile(root, revision, asset, z, x, y):
    from PIL import Image
    if not (0 <= z <= 18 and 0 <= x < (1 << z) and 0 <= y < (1 << z)):
        raise ValueError("Tile outside the grid.")
    if "-rainlive-" in asset:
        from rain_live import tile as live_tile
        return live_tile(root, asset, z, x, y)
    match = REGIONAL_ASSET.fullmatch(asset)
    if not match:
        raise ValueError("Unknown regional tile.")
    key, cadence, day = match.groups()
    if cadence.startswith("rain"):
        from regional_rain import render_tile
        return render_tile(root, decode(key), day, cadence.removeprefix("rain"), z, x, y)
    entries = mosaic_entries(root, revision, asset, (z, x, y))
    if entries is None:
        raise ValueError("Reload the archive to use the latest regional maps.")
    combined = None
    for path, source in entries:
        with closing(readonly(path)) as db:
            row = db.execute("SELECT data FROM tiles WHERE asset=? AND z=? AND x=? AND y=?",
                             (source, z, x, y)).fetchone()
        if row:
            image = Image.open(BytesIO(row[0])).convert("RGBA")
            if combined is None:
                combined = image
            else:
                combined.alpha_composite(image)
    if combined is None:
        return None
    out = BytesIO()
    combined.save(out, format="PNG", compress_level=1)
    return out.getvalue()


def rain_pixel(root, body):
    from regional_rain import sample
    lon, lat = float(body["lon"]), float(body["lat"])
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("Choose a point on the map.")
    if "-rainlive-" in body["asset"]:
        from rain_live import pixel
        return pixel(root, body["asset"], lon, lat)
    match = REGIONAL_ASSET.fullmatch(body["asset"])
    if not match or not match[2].startswith("rain"):
        raise ValueError("Unknown rainfall frame.")
    cadence = match[2][4:]
    value = sample(root, decode(match[1]), match[3], cadence, lon, lat)
    return dict(available=True, lon=lon, lat=lat, width=1, height=1, x=[.5, 1e7, 0, 0, 0, 0],
                y=[.5, 0, 1e7, 0, 0, 0], unit=rain_status(root)["periods"][cadence]["unit"], values=[value])


def climate(root, ids, daily=False, geometry=None):
    import regional_rain
    ids = checked(ids)
    cadence = "daily" if daily else "monthly"
    if not regional_rain.status(root).get("ready"):
        if daily:
            raise ValueError("Prepare regional rainfall before viewing dry spells.")
        return {"series": [], "municipalities": {}, "missing": ids, "coverage": 0}
    if geometry is None:
        data = regional_rain.history(root, ids, cadence, compare=not daily)
    else:
        data = regional_rain.spatial_history(root, ids, geometry, cadence)
    series = data["series"]
    if daily:
        if data.get("missing") or not series:
            raise ValueError("Daily rainfall is incomplete for this selection.")
        return {"start": series[0]["date"], "end": series[-1]["date"],
                "series": {"selected": [row.get("rain") for row in series]}, "rainCoverage": data["coverage"]}
    return data


def _merge_months(vegetation, rainfall):
    """Keep distinct support metrics. Missing or unpublished observations stay blank."""
    months = {row["date"][:7]: dict(row) for row in vegetation}
    for row in rainfall:
        key = row["date"][:7]
        months.setdefault(key, {}).update(rain=row.get("rain"), rainCoverage=row.get("rainCoverage", row.get("coverage")))
    return [dict(row, date=key + "-01") for key, row in sorted(months.items())]


def history(root, body, daily=False):
    ids = checked(body.get("municipalities"))
    geometry = body.get("geometry")
    if geometry is not None:
        from eco_api import geometry as validate
        geometry = validate(geometry)
    if type(body.get("rainOnly", False)) is not bool:
        raise ValueError("Choose whether the history is for rainfall only.")
    if type(body.get("compare", False)) is not bool:
        raise ValueError("Choose whether to compare north and south.")
    if body.get("compare") or body.get("terrain") is not None:
        from regional_stats import history as observations
        return observations(root, ids, geometry=geometry, terrain=body.get("terrain"),
                            compare=body.get("compare", False), daily=daily, rain_only=body.get("rainOnly", False))
    if body.get("summaryOnly") is True and body.get("rainOnly") and not geometry and not daily:
        from regional_rain import history as regional_means
        return regional_means(root, ids)
    rain = climate(root, ids, daily, geometry)
    if daily:
        return rain
    if body.get("rainOnly"):
        vegetation = {"series": [], "municipalities": {}, "missing": []}
    else:
        from regional_stats import history as observations
        vegetation = observations(root, ids, geometry=geometry)
    precipitation = rain["municipalities"]
    greenness = vegetation["municipalities"]
    return {
        **vegetation, "rainMissing": rain["missing"], "rainCoverage": rain["coverage"],
        "series": _merge_months(vegetation["series"], rain["series"]),
        "municipalities": {code: _merge_months(greenness.get(code, []), precipitation.get(code, []))
                           for code in ids if code in precipitation or code in greenness},
    }
