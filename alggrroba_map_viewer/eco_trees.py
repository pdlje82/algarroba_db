"""Interpretable, uncalibrated tree evidence. No forecast or temporal carry-forward."""
from hashlib import sha256
import json
import numpy as np
from osgeo import osr, gdal

from alhama import layer
from archive import ArchiveWriter, read_manifest, write_record
from eco_api import DATA, DEFAULTS, PRODUCTS, product
from geodata import NODATA, make_raster, pack_raster, ramp_legend, crs, keep_values
from ndvi_monthly import approved_grid

SCORE = [(0,"#654633"), (20,"#c49b58"), (40,"#e3d78b"), (60,"#8abd68"), (80,"#1b8153"), (100,"#073c38")]
SUPPORT = [(0,"#703a32"), (35,"#d49853"), (60,"#d5d9bb"), (85,"#57c6c6"), (100,"#13719a")]
GAP = [(-100,"#664392"), (-20,"#8984cb"), (0,"#e1e3cc"), (20,"#df9548"), (100,"#a62929")]
METHOD = "tree-evidence-1"
URL = "https://doi.org/10.1038/s41597-025-05021-9"


def normalise(key, a):
    """Provisional anchors, in % canopy, metres and NDVI, as shown in the viewer."""
    low, high = {"canopy": (0, 100), "height": (1, 6), "summer": (.15, .60),
                 "amplitude": (.50, .0), "stability": (.10, .0)}[key]
    return np.clip((a-low)/(high-low), 0, 1)


def combine(inputs, weights):
    shape = next(iter(inputs.values())).shape
    total, numerator, squared = (np.zeros(shape, np.float32) for _ in range(3))
    structural = np.zeros(shape, bool)
    for k, a in inputs.items():
        w = weights[k]
        if not w:
            continue
        valid = np.isfinite(a)
        if k in ("height", "canopy"):
            structural |= valid
        z = np.where(valid, normalise(k, a), 0)
        numerator += z * w
        squared += z * z * w
        total += valid * w
    supported = total > 0
    if weights["height"] or weights["canopy"]:
        supported &= structural
    denom = np.where(supported, total, 1)
    average = numerator / denom
    spread = np.sqrt(np.maximum(0, squared / denom - average**2))
    quality = 100 * total / sum(weights.values()) * np.maximum(0, 1-spread)
    return np.where(supported, 100*average, np.nan), np.where(supported, quality, np.nan)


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


def _index(record):
    return {entry["id"][4:]: {int(f["captured"][:4]): f for f in entry["frames"]}
            for entry in record["layers"]}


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


def build(root, weights, progress):
    base = read_manifest(root/"andarax.sqlite")
    grid = approved_grid(base)
    dynamics, structure = product(root,"dynamics"), product(root,"structure")
    if not dynamics or not structure or any(x["boundary"] != base["boundary"] for x in (dynamics,structure)):
        raise ValueError("Prepare vegetation dynamics and dated structural evidence for the current outline.")
    inputs = {"dynamics":dynamics["revision"], "structure":structure["revision"]}
    revision = sha256(json.dumps([METHOD,weights,inputs],sort_keys=True).encode()).hexdigest()[:16]
    target = root / PRODUCTS["trees"]
    current = product(root, "trees")
    folder = root/DATA
    folder.mkdir(parents=True,exist_ok=True)
    if (current.get("revision") == revision and (folder/"samples.json").is_file()
            and all((root / frame["values"]["path"]).is_file()
                    for item in current["layers"] for frame in item["frames"])):
        progress(stage="Reused tree evidence",done=1,total=1)
        return
    sources = {**_index(dynamics), **_index(structure)}
    years = sorted(set(sources.get("height",{})) | set(sources.get("canopy",{})))
    if not years:
        raise ValueError("No compatible structural observations were prepared.")
    sample_set = None
    layers = {}
    high = _expanded(grid["mask"])
    model_note = ("Experimental index without structural evidence." if not (weights["canopy"] or weights["height"])
                  else "Evidence index, not a probability. Requires at least one selected structural measurement.")
    note = (model_note + " Only same-year inputs contribute. Weights rescale over available inputs. "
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
            score, support = combine(data, weights)
            score[~high] = np.nan
            support[~high] = np.nan
            del data
            _publish(writer,base,grid,layers,"score",year,score,SCORE,"Tree evidence score",note)
            _publish(writer,base,grid,layers,"support",year,support,SUPPORT,"Evidence quality",
                     "Available share of selected weight times one minus weighted indicator spread. "
                     "A high value means good support and agreement, not measured accuracy.")
            if np.isfinite(support).any():
                _pattern(writer, base, grid, layers, year, support)
            if year == 2019 and np.isfinite(score).any() and weights == DEFAULTS:
                block = np.zeros_like(grid["mask"])
                burned = block.copy()
                for fire in dynamics["fires"].values():
                    with np.load(root/fire["masks"]) as saved:
                        y = int(fire["start"][:4])
                        if y <= year:
                            (block if y==year else burned).flat[saved["burned"]] = True
                sample_set = sample_points(score, grid, year, _expanded(block), _expanded(burned), revision)
            del score, support
        if not layers:
            raise ValueError("The chosen indicators have no common support. Select canopy or height.")
        discrepancy(root,writer,base,grid,dynamics,sources.get("canopy",{}),layers)
        score_years = [frame["year"] for frame in layers["score"]["frames"]]
        writer.publish({**{k:base[k] for k in ("boundary","bounds")}, "title":"Tree evidence",
                        "base":"eco-score","start":f"{min(score_years)}-01-01","end":f"{max(score_years)}-12-31",
                        "revision":revision,"inputs":inputs,"layers":list(layers.values()),"coverage":[],
                        "weights":weights,"method":METHOD})
    if sample_set:
        write_record(folder/"samples.json",sample_set)
    progress(stage="Tree evidence ready",done=len(years),total=len(years))
