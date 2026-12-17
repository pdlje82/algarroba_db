"""Read published fog assets for regional maps, 30 m regions, probes and profile comparisons."""
from functools import lru_cache
import re
import numpy as np
from archive import read_record
from fog_jobs import BASE, load, scope, published
from fog_physics import BITS, select, EXTRAPOLATED, INVERSION, LIFT, WINDWARD, AIR_VALID, WIND_VALID

AGREEMENT = ["Neither", "ICON only", "UK only", "Both", "ICON favourable · UK missing",
             "UK favourable · ICON missing", "One available · unfavourable"]


def _check(root, folder, kind, revision):
    info = read_record(folder/f"{kind}.json")
    if kind == "history":
        info = published(folder, info.get("source"), root=root)
    if not info.get("ready") or info.get("revision") != revision:
        raise ValueError("This fog map changed. Reload the current selection.")
    return info


def _available(info, first, last):
    if info.get("partial") and (first < info["first"] or last > info["last"]):
        raise ValueError(f'Fog maps are available from {info["first"]} through {info["last"]}.')


@lru_cache(maxsize=3)
def terrain(folder):
    return load(folder/"terrain.npz")


@lru_cache(maxsize=4)
def _forecast(folder, revision, model):
    return load(folder/f"{revision}-{model}.npz")


def predictions(data, cells, mechanism, model, hour, quantity):
    if model == "agreement":
        def result(key):
            if key not in data:
                blank = np.zeros(len(cells["inside"]), bool)
                return blank, blank
            valid, codes = select(data[key]["flags"][:, hour], mechanism)
            return valid, codes > 0
        a, ha = result("icon")
        b, hb = result("ukmo")
        return np.select([a & b, ha, hb, a | b],
                         [ha.astype(int) + hb*2, 4, 5, 6], default=np.nan)
    if model not in data:
        return np.full(len(cells["inside"]), np.nan)
    record = data[model]
    flags = record["flags"][:, hour]
    ok, codes = select(flags, mechanism)
    if quantity == "frequency":
        return np.where(ok, (codes > 0)*100., np.nan)
    if quantity == "dominant":
        valid, all_codes = select(flags, "all")
        return np.where(valid, all_codes, np.nan)
    if quantity == "cold":
        return cells["cold"]*100
    if quantity in ("support", "inversion", "lift", "exposure"):
        mask = {"support": EXTRAPOLATED, "inversion": INVERSION, "lift": LIFT, "exposure": WINDWARD}[quantity]
        values = ((flags & mask) != 0)*100.
        if quantity == "support":
            values = 100-values
        if quantity == "exposure":
            values *= cells["exposure"]
        required = AIR_VALID if quantity in ("support", "inversion") else WIND_VALID
        return np.where((flags & required) != 0, values, np.nan)
    return record[quantity][:, hour]


def resolve(root, asset):
    import fog
    match = re.fullmatch(r"fog-([hf])2-([0-9a-f]{16})-([0-9a-f]{12})-(.*)", asset)
    if not match:
        raise ValueError("Unknown terrain fog map.")
    mode, key, revision, tail = match.groups()
    folder = root/BASE/key
    kind = "history" if mode == "h" else "forecast"
    info = _check(root, folder, kind, revision)
    if mode == "h":
        import fog_history
        _, opts = fog.parse(f"fog-{revision}-{tail}", local=True)
        _available(info, opts["first"], opts["last"])
        cells = terrain(folder)
        return cells, fog_history.values(folder, cells, info, opts), opts["quantity"]
    params = re.fullmatch(r"([a-z]+)-(agreement|icon|ukmo)-([a-z]+)-([0-9]{1,2})", tail)
    if not params:
        raise ValueError("Unknown hourly forecast.")
    mechanism, model, q, hour = params.groups()
    if (mechanism not in BITS or int(hour) >= 48 or q not in fog.SCALES or
            q in ("immersion", "duration", "liquid", "agreement")):
        raise ValueError("Choose valid forecast settings.")
    cells = terrain(folder)
    data = {m: _forecast(folder, revision, m) for m in ("icon", "ukmo")
            if info["models"].get(m, {}).get("available") and model in (m, "agreement")}
    values = predictions(data, cells, mechanism, model, int(hour), q)
    return cells, values, "agreement" if model == "agreement" else q


def inspect(root, asset, index, cells):
    """Only return information for this cell and this exact published hour."""
    scope_label = "30 m · " + ("inside region" if cells["inside"][index] else "surroundings only") if "lookup" in cells else "Regional overview"
    details = [scope_label]
    if not asset.startswith("fog-f2-"):
        return details
    _, _, key, revision, kind, model, _, step = asset.split("-")
    folder = root/BASE/key
    info = read_record(folder/"forecast.json")
    if info.get("revision") != revision:
        return details
    for name, title in (("icon", "ICON"), ("ukmo", "UK Met")):
        if model not in ("agreement", name) or not info["models"].get(name, {}).get("available"):
            continue
        data = _forecast(folder, revision, name)
        i = index, int(step)
        flags = int(data["flags"][i])
        supported, hit = select(flags, kind)
        reason = "inputs missing" if not supported else ("unfavourable", "night cooling", "moving air", "upslope")[int(hit)]
        labels = [title, reason]
        if flags & AIR_VALID:
            gap = data["spread"][i]
            if np.isfinite(gap):
                labels.append(f"dew-point gap {gap:.1f} °C")
            labels.append(f"adjustment {data['adjustment'][i]:+.1f} °C")
            if flags & EXTRAPOLATED:
                labels.append("outside profile")
            if flags & INVERSION:
                labels.append("inversion")
        details.append(" · ".join(labels))
    return details


def profile(root, body):
    import fog
    import fog_history
    roi = body.get("roiId")
    key, _, _ = scope(root, roi or body.get("region", ""))
    folder = root/BASE/key
    import fog_cerra
    data = published(folder, fog_cerra.status(root).get("revision"), root=root)
    if not data.get("ready"):
        raise ValueError("Choose this region in CERRA history and calculate its maps first.")
    first, last = fog._range(body["first"], body["last"])
    _available(data, first, last)
    kind = body["type"]
    if kind not in BITS:
        raise ValueError("Choose a fog type.")
    cells = terrain(folder)
    index = None
    if not roi:
        index = fog._index(cells, float(body["lon"]), float(body["lat"]))
        if index is None:
            raise ValueError("This point lies outside the prepared map. Choose the overview or a closer region.")
    return fog_history.profile(folder, data, cells, dict(first=first, last=last, type=kind), index)
