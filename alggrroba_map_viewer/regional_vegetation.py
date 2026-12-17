"""Assemble vegetation products over a selected set of municipalities."""

from collections import Counter, defaultdict
from functools import lru_cache
import math
import sqlite3

from archive import read_manifest, read_record
from regional_dynamics import LAYERS, WINDOW, destination, eligible_years, fits, read_status, signature, year_inputs
from regional_fire_data import regional_fire_status


def _published(root, blocks, fire_revision):
    """Reuse unchanged years of a block while an updated year is being prepared."""
    for block in blocks:
        path = destination(root, block)
        if not path.is_file():
            continue
        monthly = block["manifest"]
        try:
            built = read_manifest(path)
        except (OSError, sqlite3.Error, ValueError):
            # The preparation worker reports and retries unreadable blocks.
            # Keep the original maps and the other municipalities usable.
            continue
        if not fits(built, monthly):
            continue
        wanted = year_inputs(monthly)
        saved = built["inputs"]
        valid = {int(y) for y, fingerprint in wanted.items() if saved.get(y) == fingerprint}
        if not valid:
            continue
        for layer in built["layers"]:
            key = layer["id"]
            if key not in LAYERS or not layer["frames"]:
                continue
            if key == "eco-sensitivity" and not built["monthlyRelease"]:
                continue
            three_year = key.removeprefix("eco-") in WINDOW
            if three_year and (not fire_revision or built.get("fireRevision") != fire_revision):
                continue
            if key == "eco-trend" and saved != wanted:
                continue
            for frame in layer["frames"]:
                year = int(frame["captured"][:4])
                if year not in valid:
                    continue
                if three_year and not {year-2, year-1}.issubset(valid):
                    continue
                yield key, layer, frame, path, block, built


def _trend_inputs(parts):
    """Only count years with published annual values in blocks contributing a trend."""
    counts = Counter()
    sizes = []
    for _, _, _, built in parts:
        # A calendar year can have twelve monthly files yet no valid annual
        # pixels. The worker omits its annual frame in that case.
        years = {int(frame["captured"][:4]) for layer in built["layers"]
                 if layer["id"] == "eco-annual" for frame in layer["frames"]}
        counts.update(years)
        sizes.append(len(years))
    if not counts:
        return {}
    return dict(firstYear=min(counts), lastYear=max(counts), minYears=min(sizes),
                maxYears=max(sizes), yearBlockCounts=dict(sorted(counts.items())))


def assemble(root, layers, key, blocks, towns, fire_revision):
    """Return one combined frame per date, with original exports kept separate."""
    originals = {l["id"]: l for l in layers if l["id"] in LAYERS}
    required = {m["id"] for m in towns if m.get("area", 0) > m.get("overlap", 0)}
    if not required:
        return {}, {}
    # Count the selected extensions only. A published block is one saved
    # spatial footprint, and a municipality may have several.
    inputs = [b["manifest"] for b in blocks if b["id"] in required]
    monthly = dict(blocks=len(inputs),
                   fullYears=sum(bool(eligible_years(m)) for m in inputs),
                   validated=sum(bool(m["monthlyRelease"]) for m in inputs))
    original_visible = any(m.get("overlap", 0) > 0 for m in towns)
    table = defaultdict(lambda: defaultdict(list))
    bounds = {}
    for layer_id, spec, frame, path, block, built in _published(root, blocks, fire_revision):
        if block["id"] not in required:
            continue
        if layer_id not in originals:
            originals[layer_id] = dict(spec, frames=[])
            layers.append(originals[layer_id])
        day = frame["captured"] if layer_id != "eco-trend" else "trend"
        table[layer_id][day].append((path, frame, block, built))
        bounds[path] = tuple(built["bounds"])

    mosaics = {}
    for layer_id, layer in originals.items():
        layer["regionalDynamics"] = True
        layer["dynamicsInputs"] = monthly
        dated = {f["captured"]: f for f in layer["frames"]}
        for date, parts in table[layer_id].items():
            if date == "trend":
                # One static trend. Each source retains its actual range for inspection.
                date = max([*dated, *(f["captured"] for _, f, _, _ in parts)])
                old = next(iter(dated.values()), None)
                dated = {}
            else:
                old = dated.get(date)
            asset = f"rg-{key}-{layer_id[4:]}-{date}"
            entries = []
            if old and original_visible:
                entries.append((root / "andarax.eco.sqlite", old["asset"]))
                item = dict(old, captured=date)
                if old["captured"] != date:
                    item.update(periodEnd=date, label=date[:4], periodStart=date[:4]+"-01-01")
            else:
                frame = parts[0][1]
                item = {k: v for k, v in frame.items() if k not in ("coverage", "values")}
                item.update(asset=asset, regionalOnly=True, captured=date, label=date[:4],
                            periodStart=date[:4]+"-01-01", periodEnd=date)
            counts = defaultdict(int)
            provisional = 0
            for path, frame, block, built in parts:
                entries.append((path, frame["asset"]))
                counts[block["id"]] += 1
                provisional += int(not built["monthlyRelease"])
            complete = (not provisional and required == set(counts) and
                        all(counts[b["id"]] == b["blockCount"] for _, _, b, _ in parts))
            coverage = dict(blocks=len(parts), provisional=provisional,
                            municipalities=sorted(counts), complete=complete)
            if layer_id == "eco-trend":
                coverage.update(_trend_inputs(parts))
            item.update(regionalTile=asset, regionalDynamics=coverage)
            dated[date] = item
            mosaics[asset] = entries
        layer["frames"] = [dated[d] for d in sorted(dated)]
    return mosaics, bounds


def attach(root, manifest, blocks):
    from regional_runtime import remember_vegetation
    region = manifest["regional"]
    if "dynamics" not in region:
        region["dynamics"] = read_status(root)
    mosaics, bounds = assemble(root, manifest["layers"], region["key"], blocks,
                               region["municipalities"], region["fires"].get("revision"))
    if not mosaics:
        return
    # Keep vegetation updates independent of the rainfall and monthly tile caches.
    revision = signature([[key, [(str(p.relative_to(root)), a) for p, a in entries]]
                          for key, entries in sorted(mosaics.items())])
    for layer in manifest["layers"]:
        if layer.get("regionalDynamics"):
            for f in layer["frames"]:
                if f.get("regionalTile"):
                    f["regionalRevision"] = revision
    remember_vegetation(root, revision, mosaics, bounds)


def refresh(root):
    """Fetch vegetation layers without invalidating the camera, timeline or analysis."""
    from regional_runtime import active, selection_key, products
    ids = active(root)
    display = read_record(root / "regional/display.json")
    towns = [t for t in display.get("items", []) if t["id"] in ids]
    original = root / "andarax.eco.sqlite"
    core = read_manifest(original) if original.is_file() else {}
    if core and core["boundary"] != read_manifest(root / "andarax.sqlite")["boundary"]:
        core = {}
    region = dict(ids=ids, key=selection_key(ids), municipalities=towns, dynamics=read_status(root),
                  fires=regional_fire_status(root))
    manifest = dict(regional=region, layers=[l for l in core.get("layers", []) if l["id"] in LAYERS])
    attach(root, manifest, products(root, ids) if ids else [])
    return dict(key=region["key"], dynamics=region["dynamics"], layers=manifest["layers"])


@lru_cache(maxsize=4096)
def tile_range(bounds, zoom):
    """Do not open dozens of off-screen SQLite databases for a single zoomed tile."""
    west, south, east, north = bounds
    n = 2 ** zoom
    def x(lon):
        return math.floor((lon+180) / 360 * n)

    def y(lat):
        return math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * n / 2)
    return x(west), y(north), x(east), y(south)
