"""Historical tree evidence, independent from the detailed 10 m product.

The catalogue and cache keys work in the plain Python viewer. The GIS worker
imports the raster readers lazily and uses the same source choices for previews,
point inspection and publishing. No acquisition runs during a calculation.
"""
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import re

from archive import ArchiveWriter, read_manifest
from calculated_layers import HISTORY
from historical_tree_sources import FOLDER
from regional_dynamics import signature, read_status
from regional_fire_data import REGIONAL_FIRES
from regional_survey_status import MOSAIC
from tree_cover_catalog import TREE_IDS

METHOD = "historical-tree-v2"
SHARED = FOLDER.parent / "shared"
OUTLINE = Path("regional/municipalities.geojson")
CSIC = "CSIC · Landsat and PNOA"
PROXY = "Global Pasture Watch · median vegetation height"
NDVI = "Saved monthly NDVI"
DETAILED = "Iberian tree cover · 10 m aggregate"
DEFAULTS = HISTORY.spec["defaults"]
FILE = re.compile(r"(csic-canopy|csic-height|gpw|glad|clms|gfcc-dated|gfcc)-(20\d\d)\.tif")
# The 2010 composite is distributed by individual scene dates instead.
EPOCHS = {2015}
OUTPUTS = {"score": ("Historical tree evidence · 30 m", HISTORY.spec["palette"]),
           "support": ("Historical evidence quality · 30 m", HISTORY.spec["qualityPalette"])}


def _stamp(path):
    try:
        s = path.stat()
        return s.st_mtime_ns, s.st_size
    except FileNotFoundError:
        return None


def _files(root):
    for path in sorted((root / FOLDER).glob("*.tif")):
        m = FILE.fullmatch(path.name)
        if not m or int(m[2]) < 2008 or (m[1] == "gfcc" and int(m[2]) not in EPOCHS):
            continue
        yield int(m[2]), m[1], path


@lru_cache(maxsize=3)
def _structure(path, edition):
    if not edition:
        return ()
    return tuple((int(f["captured"][:4]), item["id"][4:]) for item in read_manifest(path)["layers"]
                 if item["id"] in {"eco-height", "eco-canopy"} for f in item["frames"]
                 if f.get("values"))


def available_years(root, *, weights=None, require_all=False):
    """Cheap structural eligibility. The worker also enforces pixel-level overlap."""
    from eco_api import PRODUCTS
    if not (root / OUTLINE).is_file() or not (root / "andarax.sqlite").is_file():
        return []
    weights = DEFAULTS if weights is None else weights
    selected = {k for k in HISTORY.anchors if weights[k]}
    if not selected:
        return []
    have = defaultdict(set)
    for year, kind, _ in _files(root):
        have[year].add("height" if kind in ("csic-height", "gpw", "glad") else "canopy")
    for folder in (root / SHARED / "canopy").glob("20[0-9][0-9]"):
        if next(folder.glob("*.tif"), None):
            have[int(folder.name)].add("canopy")
    if (root / SHARED / "height-2020.tif").is_file():
        have[2020].add("height")
    if (root / MOSAIC).is_file():
        have[2014].add("height")
    path = root / PRODUCTS["structure"]
    for year, key in _structure(path, (_stamp(path), _stamp(Path(str(path)+"-wal"))) if path.exists() else None):
        have[year].add(key)
    return sorted(year for year, keys in have.items() if year >= 2008
                  and (selected <= keys if require_all else bool(selected & keys))
                  and not (require_all and weights["stability"] and year < 2010))


def revision(root, vegetation_revision=None):
    """Use published vegetation revisions, never the active monthly job's heartbeat."""
    from eco_api import PRODUCTS
    watch = [root / OUTLINE, root / REGIONAL_FIRES, root / SHARED / "height-2020.tif"]
    if (root / MOSAIC).is_file():
        watch.append(root / MOSAIC)
    for job in ("structure", "dynamics"):
        path = root / PRODUCTS[job]
        watch.extend([path, Path(str(path) + "-wal")])
    watch.extend(sorted((root / SHARED / "canopy").glob("20[0-9][0-9]")))
    watch.extend(p for _, _, p in _files(root))
    if vegetation_revision is None:
        vegetation_revision = read_status(root).get("revision")
    return signature([METHOD, HISTORY.spec, vegetation_revision,
                      [(p.relative_to(root).as_posix(), _stamp(p)) for p in watch]])


def _index(root, years):
    from eco_api import PRODUCTS
    from regional_tree_inputs import _original, _survey_files
    from tree_vegetation import Patch, published_vegetation
    from regional_tree_mask import footprint
    bounds, geometry = footprint(root)
    paths = [root / p for p in ("andarax.sqlite", PRODUCTS["structure"], PRODUCTS["dynamics"])]
    _, _, original = _original(root, tuple((_stamp(p), _stamp(Path(str(p)+"-wal"))) for p in paths))
    vegetation = published_vegetation(root)
    catalog = {}
    files = {(year, kind): p for year, kind, p in _files(root)}
    for year in years:
        coarse, fine = defaultdict(list), defaultdict(list)
        for key, patch in original.get(year, {}).items():
            (coarse if patch.cell == 30 else fine)[key].append(patch)
        for key, patch in _survey_files(root, year):
            fine[key].append(patch)
        for key, patches in vegetation.get(year, {}).items():
            coarse[key].extend(patches)
        for (y, kind), path in files.items():
            if year == y:
                coarse[kind].append(Patch(bounds, 30, (path,)))
        stamps = []
        for cell, group in [(30, coarse), (10, fine)]:
            for key, patches in sorted(group.items()):
                for p in patches:
                    if p.cell != cell or any(x % cell for x in p.bounds):
                        raise ValueError(f"{year} {key} is not aligned with the historical grid.")
                    for path in p.files:
                        if not path.resolve().is_relative_to(root):
                            raise ValueError("Invalid tree data path.")
                        stamps.append((key, path.relative_to(root).as_posix(), _stamp(path)))
        meta = dict(bounds=bounds, geometry=geometry, scope="regional", maskKey=(root, _stamp(root / OUTLINE)))
        catalog[year] = dict(coarse=dict(**meta, inputs=dict(coarse)), fine=dict(**meta, inputs=dict(fine)),
                             stamp=signature([bounds, _stamp(root / OUTLINE), stamps]))
    return catalog


def _select(year, coarse, fine):
    """Prefer one estimate per variable. Lower-priority products only fill holes."""
    import numpy as np
    if not coarse and not fine:
        raise ValueError(f"No historical tree data for {year}.")
    template = next(iter(coarse.values() if coarse else fine.values()))
    inputs = {k: coarse[k] for k in ("summer", "amplitude", "stability") if k in coarse}
    sources = {}
    for key in ("canopy", "height"):
        target = np.full(template.shape, np.nan, np.float32)
        survey = "PNOA · Dec 2014–Jan 2015" if year == 2014 else "PNOA · 2020"
        cover = DETAILED if year in TREE_IDS else f"Copernicus · {year} · 10 m aggregate"
        choices = [(CSIC, coarse.get("csic-" + key)), (cover if key == "canopy" else survey, fine.get(key))]
        if key == "height":
            choices.append(("GLAD · European tree canopy height", coarse.get("glad")))
        if key == "canopy":
            label = f"Copernicus · {year}" + (" reference period" if year in (2012, 2015) else "")
            choices.extend([(label, coarse.get("clms")), ("NASA GFCC · dated scenes", coarse.get("gfcc-dated")),
                            ("NASA GFCC · 2015 reference period", coarse.get("gfcc"))])
        for name, field in choices:
            if field is None:
                continue
            use = ~np.isfinite(target) & np.isfinite(field) & (field >= 0) & (field <= 100)
            if use.any():
                target[use] = field[use]
                sources.setdefault(key, set()).add(name)
        inputs[key] = target
    # A model of median vegetation height can include shrubs and low grasses.
    # Do not let it displace tree measurements or masquerade as an extra vote.
    proxy = np.zeros(template.shape, bool)
    if "gpw" in coarse:
        proxy = (~np.isfinite(inputs["height"]) & ~np.isfinite(inputs["canopy"])
                 & np.isfinite(coarse["gpw"]) & (coarse["gpw"] >= 0) & (coarse["gpw"] <= 20))
        if proxy.any():
            inputs["height"][proxy] = coarse["gpw"][proxy]
            sources.setdefault("height", set()).add(PROXY)
    for key in ("summer", "amplitude", "stability"):
        if key in inputs and np.isfinite(inputs[key]).any():
            sources[key] = {NDVI}
    return inputs, sources, proxy


def _average(samples):
    """Require a majority of the nine underlying 10 m cells, including real zeroes."""
    import numpy as np
    count = np.isfinite(samples).sum(axis=-1)
    return np.divide(np.nansum(samples, axis=-1), count, where=count >= 5,
                     out=np.full(count.shape, np.nan, np.float32))


def _points(year, index, points):
    import numpy as np
    from regional_tree_inputs import sample_points
    # Sample the exact 30 m cell that would be published, including at the boundary.
    centers = np.floor(points / 30) * 30 + 15
    centers[:, 1] = np.ceil(points[:, 1] / 30) * 30 - 15
    coarse = sample_points(index["coarse"], centers)
    fine = {}
    if index["fine"]["inputs"]:
        offsets = np.array([(x,y) for y in (10,0,-10) for x in (-10,0,10)])
        sub = (centers[:,None,:] + offsets).reshape(-1, 2)
        fine = {k: _average(v.reshape(-1,9)) for k,v in sample_points(index["fine"], sub).items()}
        from regional_tree_inputs import _packed_mask
        west, south, east, north = index["fine"]["bounds"]
        cols = ((centers[:,0]-west)//10).astype(int)
        rows = ((north-centers[:,1])//10).astype(int)
        mask = _packed_mask(*index["fine"]["maskKey"])
        inside = (cols >= 0) & (cols < (east-west)//10) & (rows >= 0) & (rows < mask.shape[0])
        inside[inside] = (mask[rows[inside], cols[inside]//8] >> (cols[inside]%8)) & 1
        for array in fine.values():
            array[~inside] = np.nan
    return _select(year, coarse, fine)


@lru_cache(maxsize=1)
def _preview_index(root, years, edition):
    return _index(root, years), {}


def sample(root, body, projection, stamp):
    import numpy as np
    from eco_tree_preview import _locations
    from geodata import lonlat_bounds
    root = Path(root).resolve()
    year, years = body["year"], tuple(available_years(root))
    if year not in years:
        raise ValueError("No saved historical tree observations for this year.")
    catalog, cache = _preview_index(root, years, revision(root))
    key = (year, tuple(body.get("bounds", ())))
    if "bounds" in body and key in cache:
        return cache[key]
    index = catalog[year]
    result, points = _locations(body, lonlat_bounds(index["coarse"]["bounds"]), projection)
    result.update(scope="regional", historySources=[], proxyHeight=False)
    if points is not None:
        data, sources, proxy = _points(year, index, points)
        result["inputs"] = {k: np.where(np.isfinite(v), v, None).tolist() for k,v in data.items()}
        result["historySources"] = sorted(set().union(*sources.values()))
        if "point" in body:
            result["proxyHeight"] = bool(proxy[0])
    if "bounds" in body:
        cache.clear()
        cache[key] = result
    return result


def _window(year, index, bounds, mask):
    import numpy as np
    from regional_tree_inputs import read_window
    coarse = read_window(index["coarse"], bounds, mask, cell=30)
    fine = {}
    if index["fine"]["inputs"]:
        h, w = mask.shape
        for key, values in read_window(index["fine"], bounds).items():
            blocks = values.reshape(h, 3, w, 3).transpose(0, 2, 1, 3)
            fine[key] = _average(blocks.reshape(h, w, 9))
            fine[key][~mask] = np.nan
    return _select(year, coarse, fine)


def _calculate(year, index, mask, weights, require_all):
    import numpy as np
    from geodata import NODATA
    west, _, east, north = index["coarse"]["bounds"]
    result = {k: np.full(mask.shape, NODATA, np.int16) for k in OUTPUTS}
    coverage = dict.fromkeys(DEFAULTS, 0)
    sources, count, fallback = set(), 0, 0
    single, complete = 0, 0
    selected = sum(weight > 0 for weight in weights.values())
    for start in range(0, mask.shape[0], 240):
        rows = slice(start, min(mask.shape[0], start + 240))
        if not mask[rows].any():
            continue
        bounds = west, north - rows.stop*30, east, north - rows.start*30
        data, attribution, proxy = _window(year, index, bounds, mask[rows])
        for k, values in data.items():
            coverage[k] += int(np.isfinite(values).sum())
        score, support = HISTORY.combine(data, weights, require_all=require_all)
        valid = np.isfinite(score)
        count += int(valid.sum())
        used = np.zeros(valid.shape, np.uint8)
        for key, values in data.items():
            if weights[key]:
                used += np.isfinite(values)
        single += int((valid & (used == 1)).sum())
        complete += int((valid & (used == selected)).sum())
        if weights["height"]:
            fallback += int((proxy & valid).sum())
        for key, names in attribution.items():
            if weights[key] and (valid & np.isfinite(data[key])).any():
                sources.update(names)
        for key, values in (("score", score), ("support", support)):
            result[key][rows] = np.where(valid, np.rint(values), NODATA)
    if not count:
        return None
    if not fallback:
        sources.discard(PROXY)
    total = int(mask.sum())
    labels = sorted(sources)
    return result, dict(coverage=round(100*count/total, 5), proxyCoverage=round(100*fallback/total, 5),
                        singleInputCoverage=round(100*single/total, 5),
                        completeInputCoverage=round(100*complete/total, 5), selectedInputs=selected,
                        treeCoverage={k:round(100*n/total, 5) for k,n in coverage.items()},
                        historySources=labels, dataSource=" · ".join(labels),
                        survey=" / ".join(name for name in labels if name != NDVI))


def _publish(writer, bounds, year, result, stats):
    from hashlib import sha256
    from geodata import make_raster, lonlat_bounds, keep_values, pack_raster
    frames = {}
    for key, data in result.items():
        title, palette = OUTPUTS[key]
        digest = sha256(str((METHOD, bounds, palette)).encode())
        digest.update(data)
        asset = f"eco-history-{key}-{year}-{digest.hexdigest()[:16]}"
        ds = make_raster(bounds, data, names=[title], units=["points"])
        existing = writer.asset(asset)
        if existing and not (writer.target.parent / existing["values"]["path"]).is_file():
            if keep_values(writer.target, asset, ds)["path"] != existing["values"]["path"]:
                raise ValueError("Check the saved historical evidence values.")
        saved = pack_raster(writer, asset, ds, {}, lonlat_bounds(bounds), 12, palette=palette)
        frames[key] = dict(saved, **stats, year=year, label=str(year), interval="year",
                           captured=f"{year}-12-31", periodStart=f"{year}-01-01", periodEnd=f"{year}-12-31",
                           regionalTree=True, regionalTile=asset)
    return frames


def _layers(rows, require_all):
    from alhama import layer
    from import_products import GROUP_VEGETATION
    from geodata import ramp_legend
    rule = ("Requires all selected inputs." if require_all else "Weights rescale over available inputs.")
    notes = {
        "score": "Experimental 0–100 evidence index. " + rule + " Each cell needs tree cover or height. "
                 "CSIC annual forest estimates have priority. Local 10 m data, European canopy height, "
                 "Copernicus or NASA reference data supplement gaps. Where neither tree input exists, "
                 "modelled median vegetation height can include shrubs. Compare similar sources and support.",
        "support": "Available share of selected weight reduced for disagreement among indicators. "
                   "This is support for the historical index. It does not measure accuracy or account for "
                   "shared Landsat inputs. Check the annual source list before interpreting changes."
    }
    return [layer("eco-history-"+key, title, GROUP_VEGETATION, "event", [r[key] for r in rows],
                  "Algarroba · historical tree evidence", "https://bosques.csic.es/", note=notes[key],
                  resolution=30, legend=ramp_legend(palette), regionalTree=True, unit="points")
            for key, (title, palette) in OUTPUTS.items()]


def build(root, weights, progress, *, require_all=False):
    """Atomically publish both 30 m layers, reusing years with unchanged inputs."""
    from eco_api import PRODUCTS, product
    from geodata import cutline_mask
    from tree_vegetation import vegetation_record
    root = Path(root).resolve()
    base = read_manifest(root / "andarax.sqlite")
    current = product(root, "history")
    vegetation_revision = read_status(root).get("revision")
    source_revision = revision(root, vegetation_revision)
    years = tuple(available_years(root, weights=weights, require_all=require_all))
    if not years:
        raise ValueError("No compatible historical tree sources are saved for the selected inputs.")
    progress(stage="Checking the 30 m tree sources", done=0, total=len(years))
    snapshots = _index(root, years)
    check = vegetation_record(root, vegetation_revision, years, weights)
    ref = snapshots[years[0]]["coarse"]
    bounds = ref["bounds"]
    west, south, east, north = bounds
    mask = cutline_mask(ref["geometry"], bounds, (east-west)//30, (north-south)//30)
    stamps = {str(y):signature([METHOD, HISTORY.spec, snapshots[y]["stamp"], weights, require_all]) for y in years}
    previous = defaultdict(dict)
    for entry in current.get("layers", []):
        for frame in entry["frames"]:
            previous[frame["year"]][entry["id"].removeprefix("eco-history-")] = frame
    target = root / PRODUCTS["history"]
    published = []
    with ArchiveWriter(target, resume=True, append=target.is_file()) as writer:
        for i, year in enumerate(years):
            progress(stage="Calculating historical tree evidence", done=i, total=len(years), detail=str(year))
            rows = previous[year]
            if (current.get("yearRevisions", {}).get(str(year)) == stamps[str(year)] and set(rows) == set(OUTPUTS)
                    and all((root / r["values"]["path"]).is_file() and writer.asset(r["asset"]) for r in rows.values())):
                published.append(rows)
                continue
            result = _calculate(year, snapshots[year], mask, weights, require_all)
            if result is None:
                continue
            progress(stage="Rendering historical tree maps", done=i, total=len(years), detail=str(year))
            published.append(_publish(writer, bounds, year, *result))
        if not published:
            raise ValueError("No cell has the selected historical evidence. Check the inputs and coverage rule.")
        layers = _layers(published, require_all)
        writer.publish(dict(title="Historical tree evidence", base="eco-history-score", bounds=base["bounds"],
                            boundary=base["boundary"], layers=layers, coverage=[],
                            start=published[0]["score"]["periodStart"], end=published[-1]["score"]["periodEnd"],
                            method=METHOD, weights=weights, requireAll=require_all, sourceRevision=source_revision,
                            revision=signature(stamps), yearRevisions=stamps, vegetationCheck=check))
    progress(stage="Historical tree evidence ready", done=len(years), total=len(years))
