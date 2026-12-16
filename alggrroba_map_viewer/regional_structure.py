"""On-demand structural evidence for one mapped fire or one municipality.

Only a missing 2020 Andalucía canopy-height tile can trigger a network request.
Earlier height and crown-cover evidence comes exclusively from saved sources.
The original tree model, sample reviews and pilot grids remain read-only.
"""
from hashlib import sha256
from pathlib import Path
import re

from archive import ArchiveWriter, preparation_lock, read_manifest, read_record
from regional_fire_data import REGIONAL_FIRES, event_key

ROOT = Path("regional/structure")
SOURCE = "https://doi.org/10.5281/zenodo.13946862"
LAYER = re.compile(r"(?:eco-)?regional-tree-([0-9a-f]{16})-(?:canopy|height|score|support)(?:-\d{4}-[0-9a-f]{16})?")


def asset_archive(token):
    match = LAYER.fullmatch(token)
    return ROOT / match[1] / "structure.sqlite" if match else None


def attach(root, manifest):
    """Expose only active studies. Never mix their frames into the Andarax layers."""
    region = manifest.get("regional")
    if not region:
        return manifest
    records = []
    revisions = None
    for target in sorted((root / ROOT).glob("*/structure.sqlite")):
        if not re.fullmatch(r"[a-f0-9]{16}", target.parent.name):
            continue
        record = read_manifest(target)
        scope = record["scope"]
        if not set(scope["ids"]).intersection(region["ids"]):
            continue
        if scope["fire"]:
            if revisions is None:
                revisions = {event["id"]: event["properties"]["eventRevision"]
                             for event in read_record(root / REGIONAL_FIRES).get("features", [])}
            if revisions.get(scope["fire"]) != scope["eventRevision"]:
                continue
        manifest["layers"].extend(record["layers"])
        records.append({**scope, "revision": record["revision"], "layers": [layer["id"] for layer in record["layers"]]})
    region["structure"] = records
    if records:
        versions = [manifest.get("revision", ""), *(entry["revision"] for entry in records)]
        manifest["revision"] = sha256("|".join(versions).encode()).hexdigest()[:24]
    return manifest


def _scope(root, ids, fire):
    if fire:
        data = read_record(root / REGIONAL_FIRES)
        event = next((e for e in data.get("features", []) if e["id"] == fire), None)
        if not event or event["geometry"]["type"] not in ("Polygon", "MultiPolygon"):
            raise ValueError("Choose a mapped fire perimeter for structural evidence.")
        props = event["properties"]
        return event["geometry"], {"fire": fire, "name": props["name"] + " · " + (props["start"] or props["visibleFrom"])[:4],
                                  "eventRevision": props["eventRevision"],
                                  "ids": [p["id"] for p in data["parts"][fire]]}
    if not ids or len(ids) != 1:
        raise ValueError("Choose one municipality or a mapped fire for structural evidence.")
    areas = read_record(root / "regional/municipalities.geojson")
    for item in areas.get("features", []):
        fields = item["properties"]
        if fields["id"] == ids[0] and fields["proposed"]:
            return item["geometry"], {"fire": None, "ids": ids, "name": fields["name"]}
    raise ValueError("Choose a municipality in the approved region.")


def _grid(shape):
    import json
    from osgeo import ogr
    from geodata import ANALYSIS_CRS, geometry_bounds, rectangle, transform_geometry
    from eco_structure_survey import grid_and_mask

    whole = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(shape)), 4326, ANALYSIS_CRS)
    # The published 2020 raster has 52,200 × 30,400 cells. Do not silently
    # present unsupported islands (notably Alborán) as zero-height vegetation.
    supported = whole.Intersection(rectangle((100000, 3986000, 622000, 4290000)))
    if supported.IsEmpty() or supported.GetArea() <= 0:
        raise ValueError("The chosen area is outside the Andalucía height survey.")
    geo = transform_geometry(supported, ANALYSIS_CRS, 4326)
    base = {"boundary": json.loads(geo.ExportToJson()), "bounds": list(geometry_bounds(geo))}
    grid = grid_and_mask(base)
    if not grid["mask"].any():
        raise ValueError("No 10 m pixel centre falls inside the selected footprint.")
    return base, grid, max(0, (whole.GetArea() - supported.GetArea()) / 10000)


def _read(paths, grid, method="near"):
    import numpy as np
    from osgeo import gdal
    from geodata import NODATA

    if not paths:
        return np.full_like(grid["mask"], np.nan, dtype=np.float32)
    with gdal.Warp("", [str(path) for path in paths], format="MEM", dstSRS="EPSG:25830",
                   outputBounds=grid["bounds"], width=grid["width"], height=grid["height"],
                   resampleAlg=method, outputType=gdal.GDT_Float32, dstNodata=NODATA) as raster:
        data = raster.ReadAsArray()
    data[(data == NODATA) | ~grid["mask"]] = np.nan
    return data


def _recent_height(root, grid, progress):
    """Reuse the original 128-pixel tiles without writing into the old source cache."""
    import numpy as np
    from eco_structure_crops import FOLDER
    from eco_structure_survey import second_height
    from geodata import NODATA

    mask = grid["mask"].copy()
    west, _, _, north = grid["bounds"]
    row, col = round((4290000 - north) / 10), round((west - 100000) / 10)
    paths = []
    for path in (root / FOLDER / "chm2020").glob("*.tif"):
        match = re.fullmatch(r"(\d+)-(\d+)", path.stem)
        if not match:
            continue
        r, c = int(match[1]) * 128 - row, int(match[2]) * 128 - col
        if r + 128 <= 0 or c + 128 <= 0 or r >= grid["height"] or c >= grid["width"]:
            continue
        mask[max(0, r):r+128, max(0, c):c+128] = False
        paths.append(path)
    data = _read(paths, grid)
    if mask.any():
        extra = second_height(root / ROOT / "shared", grid, mask, progress)
        data[mask] = extra[mask]
    data[(data == NODATA) | (data < 0) | (data >= 80)] = np.nan
    return data


def build(root, ids, fire, progress):
    import numpy as np
    from alhama import layer
    from eco_api import DEFAULTS
    from eco_structure import HEIGHT, COVER, SU, IGN, _frame
    from eco_structure_crops import FOLDER, TREE_IDS
    from eco_trees import SCORE, SUPPORT, combine
    from geodata import ramp_legend
    from import_products import GROUP_VEGETATION
    from ndvi_observations import signature

    root = Path(root).resolve()
    shape, scope = _scope(root, ids, fire)
    key = event_key("fire:" + fire if fire else "municipality:" + ids[0])
    path = root / ROOT / key / "structure.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    progress(stage="Checking the selected vegetation footprint", detail=scope["name"])
    base, grid, outside = _grid(shape)
    scope["excludedHa"] = round(outside, 2)
    definitions = {
        "height": ("Vegetation height", "m", HEIGHT, SOURCE,
                   "The 2014/15 IGN laser survey uses peak positive vegetation returns where saved. "
                   "Guerra-Hernández et al. derived 2020 canopy height from laser scans using a pit-free method. "
                   "Changes between surveys may reflect the different methods."),
        "canopy": ("Crown cover", "%", COVER, SU,
                   "Saved Su et al. tree coverage estimates from GEDI and Sentinel. Water and unmodelled locations may be zero. Shrubs and orchards can be confused."),
        "score": ("Tree evidence", "points", SCORE, SOURCE,
                  "Exploratory structural index from same-year crown cover (0–100%) and height (1–6 m). "
                  "Weights 45 and 30 rescale over present inputs. A high score alone does not establish tree presence."),
        "support": ("Evidence support", "points", SUPPORT, SOURCE,
                    "Available share of the selected structural weights reduced by disagreement. A single survey gives partial support. This does not measure accuracy."),
    }
    frames = {name: [] for name in definitions}
    weights = {k: DEFAULTS[k] for k in ("canopy", "height")}

    def publish(name, values, year, survey, source, day=None, period=None):
        title, unit, palette, _, _ = definitions[name]
        entry = _frame(writer, base, grid, f"regional-tree-{key}-{name}", values, year,
                       title, unit, palette, source, survey, day, period)
        frames[name].append(entry)

    years = sorted({2014, 2020, *TREE_IDS})
    with preparation_lock(path), ArchiveWriter(path, append=path.is_file(), resume=True) as writer:
        for i, year in enumerate(years):
            progress(stage="Checking dated structural evidence", done=i, total=len(years), detail=str(year))
            indicators = {}
            day, period = None, None
            if year in TREE_IDS:
                cover = _read(sorted((root / FOLDER / "su").glob(f"{year}-*/cover.tif")), grid)
                cover[(cover < 0) | (cover > 100)] = np.nan
                if np.isfinite(cover).any():
                    indicators["canopy"] = cover
                    publish("canopy", cover, year, str(year), "Su et al. (2025) · GEDI and Sentinel")
            if year in (2014, 2020):
                if year == 2014:
                    from regional_survey_status import MOSAIC
                    saved = root / MOSAIC
                    paths = [saved] if saved.is_file() else sorted((root / FOLDER / "mdsnv").glob("*.tif"))
                    heights = _read(paths, grid, "max")
                    heights[(heights <= 0) | (heights > 80)] = np.nan
                    source = "IGN PNOA-LiDAR MDSnV · CC BY 4.0"
                    period = ("2014-12-01", "2015-01-31")
                    day = "2014-12-31"
                    survey = "Dec 2014 – Jan 2015"
                else:
                    heights = _recent_height(root, grid, progress)
                    source = "Guerra-Hernandez et al. (2024) · PNOA-LiDAR · doi:10.5281/zenodo.13946862"
                    period = ("2020-07-01", "2020-10-31")
                    day = period[0]
                    survey = "Jul – Oct 2020"
                if np.isfinite(heights).any():
                    indicators["height"] = heights
                    publish("height", heights, year, survey, source, day, period)
            if indicators:
                score, support = combine(indicators, weights)
                titles = " + ".join(indicators)
                for name, array in (("score", score), ("support", support)):
                    publish(name, array, year, f"{year} · {titles}", "Algarroba · " + titles,
                            day if "canopy" not in indicators else None, period if "canopy" not in indicators else None)
        layers = []
        for name, values in frames.items():
            if not values:
                continue
            title, unit, palette, url, note = definitions[name]
            if outside > .005:
                note += f" The survey excludes {outside:.2f} ha beyond its footprint."
            if name in ("score", "support"):
                note += " Only structural evidence contributes. Compare dates with similar coverage."
            note += " The exported raster covers this study, including any parts outside the active municipality selection."
            if name == "height" and not any(f["year"] == 2020 for f in values):
                url = IGN
            layers.append(layer(f"regional-tree-{key}-{name}", title + " · " + scope["name"], GROUP_VEGETATION,
                                "event", values, "Dated structural surveys · " + scope["name"], url,
                                note=note, legend=ramp_legend(palette), resolution=10, unit=unit,
                                regional=True, product="structure", fire=fire, scope=scope))
        if not layers:
            raise ValueError("No dated structural evidence was available for this footprint.")
        items = [f for item in layers for f in item["frames"]]
        dates = [f["captured"] for f in items]
        result = {**base, "base": layers[0]["id"], "title": "Vegetation · " + scope["name"],
                  "revision": signature([scope, [f["asset"] for f in items]]), "weights": weights,
                  "scope": scope, "layers": layers, "start": min(dates), "end": max(dates), "coverage": []}
        writer.publish(result)
    progress(stage="Regional vegetation ready", done=1, total=1, detail=scope["name"])
    return result
