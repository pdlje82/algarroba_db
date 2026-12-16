"""Interpretable, uncalibrated tree evidence. No forecast or temporal carry-forward."""
from contextlib import closing
from hashlib import sha256
import json
import numpy as np
from osgeo import osr, gdal

from alhama import layer
from calculated_layers import TREE
from archive import ArchiveWriter, published_layers, read_manifest, readonly, write_record
from eco_api import DATA, DEFAULTS, NO_COMMON_YEAR, PRODUCTS, common_tree_years, product, tree_region, tree_sources
from geodata import NODATA, make_raster, pack_raster, ramp_legend, crs, keep_values
from ndvi_monthly import approved_grid

SCORE = TREE.spec["palette"]
SUPPORT = TREE.spec["qualityPalette"]
GAP = [(-100,"#664392"), (-20,"#8984cb"), (0,"#e1e3cc"), (20,"#df9548"), (100,"#a62929")]
METHOD = "tree-evidence-1"
URL = "https://doi.org/10.1038/s41597-025-05021-9"


normalise = TREE.normalise
combine = TREE.combine


def read_grid(root, frame, grid):
    path = (root / frame["values"]["path"]).resolve()
    if not path.is_relative_to((root/"values").resolve()) or path.suffix != ".tif":
        raise ValueError("Invalid grid path.")
    with gdal.Open(str(path)) as ds:
        rows, cols = grid["mask"].shape
        scale = ds.RasterXSize // cols
        west, _, _, north = grid["bounds"]
        if (scale not in (1, 3) or ds.RasterXSize != scale*cols or ds.RasterYSize != scale*rows
                or not ds.GetSpatialRef().IsSame(crs(25830))
                or not np.allclose(ds.GetGeoTransform(), [west,30/scale,0,north,0,-30/scale], rtol=0, atol=1e-4)):
            raise ValueError(f"{path.name} does not match the study grid.")
        band = ds.GetRasterBand(1)
        values = band.ReadAsArray().astype(np.float32)
        values[values == band.GetNoDataValue()] = np.nan
        return values


def _publish(writer, base, grid, collection, name, year, data, palette, title, note, *, fire=None):
    if not np.isfinite(data).any():
        return
    key = "eco-" + name
    # Whole numbers suffice for these provisional indices.
    a = np.where(np.isfinite(data), np.round(data), NODATA).astype(np.int16)
    asset = f"{key}-{year}-{sha256(a.tobytes()).hexdigest()[:16]}"
    res = 30 if fire else 10
    extra = {"fireId": fire} if fire else {}
    spec = {"captured": f"{year}-12-31", "label": str(year), "interval": "year", "year": year, **extra}
    ds = make_raster(grid["bounds"], a, names=[title], units=["points"])
    _repair_values(writer, asset, ds)
    found = pack_raster(writer, asset, ds, spec, base["bounds"], 12 if fire else 13, palette=palette)
    if name not in collection:
        collection[name] = layer(key, title, "Vegetation and ecosystem condition", "event", [],
                                 "Algarroba · dated canopy, vegetation height and NDVI evidence", URL,
                                 note=note, legend=ramp_legend(palette), resolution=res)
    collection[name]["frames"].append({**found, **spec})


def sample_points(score, grid, year, excluded, fires, model):
    """Fixed 1 km spatial blocks separate review and holdout locations."""
    rng = np.random.default_rng(12617)
    chosen = []
    bins = np.where(np.isfinite(score), np.minimum(4, np.floor(score / 20)), -1).astype("int8")
    bins[excluded] = -1
    width = bins.shape[1]
    convert = osr.CoordinateTransformation(crs(25830), crs(4326))
    west, _, _, north = grid["bounds"]
    pools = []
    for burned in (True, False):
        for level in range(5):
            candidates = np.flatnonzero((bins == level) & (fires == burned))
            if len(candidates):
                positions = rng.choice(candidates, size=min(600, len(candidates)), replace=False)
                pools.append((burned, level, list(positions)))
    occupied = set()
    while len(chosen) < 300 and any(pool for _, _, pool in pools):
        for burned, level, pool in pools:
            if len(chosen) == 300:
                break
            while pool:
                y, x = divmod(int(pool.pop()), width)
                if (y//10, x//10) not in occupied:
                    break
            else:
                continue
            occupied.add((y//10, x//10))
            lon, lat, _ = convert.TransformPoint(west+x*10+5, north-y*10-5)
            split = sha256(f"{x//100}/{y//100}".encode()).digest()[0] < 77
            chosen.append(dict(id=f"s{year}-{x}-{y}", year=year, score=round(float(score[y,x]),1),
                               lon=round(lon,7), lat=round(lat,7), holdout=split,
                               stratum=f"{'Burned' if burned else 'Landscape'} · {20*level}–{20*(level+1)}"))
    return {"samples":chosen, "model": model, "year": year}


def _expanded(values):
    return values.repeat(3, axis=0).repeat(3, axis=1)


def discrepancy(root, writer, base, grid, dynamics, cover, layers):
    """Compare two recovery proxies only for burn sites with a mapped canopy baseline."""
    for f in next((l["frames"] for l in dynamics["layers"] if l["id"]=="eco-recovery"), []):
        fire = f["fireId"]
        start = int(dynamics["fires"][fire]["start"][:4])
        year = int(f["captured"][:4])
        before = [y for y in cover if start-3 <= y < start]
        if not before or year not in cover or year <= start:
            continue
        observed = read_grid(root, f, grid)
        def aggregate(y):
            a = read_grid(root, cover[y], grid).reshape(grid["height"],3,grid["width"],3)
            return np.mean(a, axis=(1,3))
        previous = aggregate(max(before))
        current = aggregate(year)
        ratio = np.divide(100*current, previous, out=np.full_like(previous,np.nan), where=previous >= 10)
        _publish(writer, base, grid, layers, "discrepancy", year, observed-ratio, GAP,
                 "Greenness–canopy gap",
                 f"Greenness recovery relative to matched land minus canopy as a percentage of "
                 f"{max(before)} cover. Positive values mean greener recovery than crown recovery. "
                 "Requires all nine canopy cells, at least 10% prior crowns and same-year imagery. "
                 "Different baselines make this a screening measure.", fire=fire)


def _repair_values(writer, asset, ds):
    frame = writer.asset(asset)
    if frame and not (writer.target.parent / frame["values"]["path"]).is_file():
        if keep_values(writer.target, asset, ds)["path"] != frame["values"]["path"]:
            raise ValueError("Rebuilt tree values differ from the saved map.")
    return frame


def _pattern(writer, base, grid, layers, year, support):
    from PIL import Image
    from geodata import display_tiles, warp

    weak = np.isfinite(support) & (support < 70)
    mask = weak.astype("int16")
    ds = make_raster(grid["bounds"], mask)
    asset = f"eco-hatch-{year}-{sha256(mask.tobytes()).hexdigest()[:16]}"
    def paint(extent, width, height):
        values = warp(ds, extent, width, height).ReadAsArray()
        y, x = np.ogrid[:height, :width]
        stripe = (x+y) % 10
        rgba = np.zeros((height, width, 4), dtype=np.uint8)
        rgba[(values == 1) & (stripe < 2)] = (11, 34, 46, 155)
        rgba[(values == 1) & (stripe == 2)] = (255, 242, 191, 170)
        return Image.fromarray(rgba)
    frame = _repair_values(writer, asset, ds)
    if not frame:
        frame = {"asset": asset, "minZoom":7, "maxZoom":12, "captured":f"{year}-12-31",
                 "label":str(year), "year":year, "values":keep_values(writer.target, asset, ds)}
        with writer.write_asset(asset, frame, allow_empty=True) as add:
            if weak.any():
                add(display_tiles(base["bounds"], 12, paint))
    if "hatch" not in layers:
        layers["hatch"] = layer("eco-hatch", "Low support", "Vegetation and ecosystem condition",
                                "event", [], "Algarroba", URL, note="Evidence support below 70.", resolution=10)
    layers["hatch"]["frames"].append(frame)


def _intact(target, current):
    """Rebuild if either the numeric raster or its display asset was lost."""
    with closing(readonly(target)) as db:
        assets = {row[0] for row in db.execute("SELECT id FROM assets")}
    return all(frame["asset"] in assets and (target.parent / frame["values"]["path"]).is_file()
               for layer in published_layers(current) for frame in layer["frames"])


def build(root, weights, progress, *, require_all=False):
    base = read_manifest(root/"andarax.sqlite")
    grid = approved_grid(base)
    dynamics, structure = product(root,"dynamics"), product(root,"structure")
    if not dynamics or not structure or any(x["boundary"] != base["boundary"] for x in (dynamics,structure)):
        raise ValueError("Prepare vegetation dynamics and dated structural evidence for the current outline.")
    inputs = {"dynamics":dynamics["revision"], "structure":structure["revision"]}
    method = METHOD + "-all" if require_all else METHOD
    core_revision = sha256(json.dumps([method,weights,inputs],sort_keys=True).encode()).hexdigest()[:16]
    revision, snapshots = core_revision, {}
    if tree_region(root):
        from eco_api import mainland_tree_revision
        from regional_dynamics import read_status
        from regional_tree_model import METHOD as regional_method, snapshot
        from tree_vegetation import vegetation_record
        progress(stage="Checking saved mainland tree inputs", done=0, total=1)
        vegetation_revision = read_status(root).get("revision")
        checked = mainland_tree_revision(root, weights, vegetation_revision)
        snapshots = snapshot(root)
        checks = dict(checkedSources=checked,
                      vegetationCheck=vegetation_record(root, vegetation_revision, snapshots, weights))
        stamps = [s["revision"] for s in snapshots.values()]
        revision = sha256(json.dumps([core_revision, regional_method, stamps]).encode()).hexdigest()[:16]
    review_model = weights == DEFAULTS and not require_all
    target = root / PRODUCTS["trees"]
    current = product(root, "trees")
    folder = root/DATA
    folder.mkdir(parents=True,exist_ok=True)
    if (current.get("revision") == revision and (not review_model or (folder/"samples.json").is_file())
            and _intact(target, current)):
        # A new vegetation release may only change years outside the survey.
        # Record the successful check without rewriting unchanged score tiles.
        if snapshots and any(current["regionalTree"].get(k) != v for k, v in checks.items()):
            current["regionalTree"].update(checks)
            with ArchiveWriter(target, append=True) as writer:
                writer.publish(current, verify=False)
        progress(stage="Reused tree evidence",done=1,total=1)
        return
    sources = tree_sources(dynamics, structure)
    years = (common_tree_years(sources, weights) if require_all else
             sorted(set(sources.get("height", {})) | set(sources.get("canopy", {}))))
    if not years and not snapshots:
        raise ValueError(NO_COMMON_YEAR if require_all else "No compatible structural observations were prepared.")
    sample_set = None
    layers = {}
    high = _expanded(grid["mask"])
    model_note = ("Experimental index without structural evidence." if not (weights["canopy"] or weights["height"])
                  else "Evidence index, not a probability. Requires at least one selected structural measurement.")
    rule = ("Every selected input must be available in the same year at this pixel." if require_all else
            "Only same-year inputs contribute. Weights rescale over available inputs.")
    note = (f"{model_note} {rule} "
            "Crown cover uses 0–100%, height 1–6 m, summer NDVI 0.15–0.60, inverted fluctuation 0.50–0 "
            "and inverted three-year variability 0.10–0. Greenness is measured at 30 m. "
            "Irrigated crops and shrubs can score highly. Compare only similar evidence support.")
    with ArchiveWriter(target, resume=True, append=target.is_file()) as writer:
        for i, year in enumerate(years):
            progress(stage="Combining dated tree indicators",done=i,total=len(years),detail=str(year))
            data = {}
            for key, weight in weights.items():
                frame = sources.get(key,{}).get(year)
                if frame and weight:
                    values = read_grid(root, frame, grid)
                    data[key] = _expanded(values) if values.shape==grid["mask"].shape else values
            if not data:
                continue
            score, support = combine(data, weights, require_all=require_all)
            score[~high] = np.nan
            support[~high] = np.nan
            del data
            _publish(writer,base,grid,layers,"score",year,score,SCORE,"Tree evidence score",note)
            _publish(writer,base,grid,layers,"support",year,support,SUPPORT,"Evidence quality",
                     "Available share of selected weight times one minus weighted indicator spread. "
                     "A high value means good support and agreement, not measured accuracy.")
            if np.isfinite(support).any():
                _pattern(writer, base, grid, layers, year, support)
            if review_model and year == 2019 and np.isfinite(score).any():
                block = np.zeros_like(grid["mask"])
                burned = block.copy()
                for fire in dynamics["fires"].values():
                    with np.load(root/fire["masks"]) as saved:
                        y = int(fire["start"][:4])
                        if y <= year:
                            (block if y==year else burned).flat[saved["burned"]] = True
                sample_set = sample_points(score, grid, year, _expanded(block), _expanded(burned), core_revision)
            del score, support
        regional = {}
        if snapshots:
            from regional_tree_model import build as extend
            regional = extend(writer, snapshots, weights, require_all, note, progress, current)
            regional.update(checks)
            for item in regional["layers"]:
                # Preserve a valid original catalogue even if only regional cells qualify.
                if item["id"] == "eco-score" and "score" not in layers:
                    layers["score"] = dict(item, frames=[])
        if not layers:
            if require_all:
                raise ValueError("No pixel has every selected indicator in the same year. "
                                 "Deselect a missing input or allow scores from available inputs.")
            raise ValueError("The chosen indicators have no common support. Select canopy or height.")
        discrepancy(root,writer,base,grid,dynamics,sources.get("canopy",{}),layers)
        score_years = [frame["year"] for frame in layers["score"]["frames"]]
        score_years.extend(frame["year"] for item in regional.get("layers", []) if item["id"] == "eco-score"
                           for frame in item["frames"])
        writer.publish({**{k:base[k] for k in ("boundary","bounds")}, "title":"Tree evidence",
                        "base":"eco-score","start":f"{min(score_years)}-01-01","end":f"{max(score_years)}-12-31",
                        "revision":revision,"inputs":inputs,"layers":list(layers.values()),"coverage":[],
                        "weights":weights,"requireAll":require_all,"method":method,"regionalTree":regional})
    if sample_set:
        write_record(folder/"samples.json",sample_set)
    progress(stage="Tree evidence ready",done=len(years),total=len(years))
