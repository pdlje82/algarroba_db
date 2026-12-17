"""Small, local fog screens. Shared source files and bounded in-memory results only."""
import datetime as dt
import hashlib
import math
import re
import threading
from functools import lru_cache

from archive import preparation_lock, PreparationBusy, read_record, write_record
from regional_runtime import active

TYPES = ("all", "radiation", "advection", "orographic")
LABELS = ["None", "Radiation", "Advection", "Orographic"]
MIST = ("#163444", "#22637a", "#36abae", "#8ce1c4", "#fcf1a2", "#fcad6b")
AIR = ("#253647", "#445f89", "#508db2", "#50c4c0", "#cbf5d4")
SCALES = {
    "frequency": ("%", [0, .25, .75, 1.5, 4, 10], MIST),
    "duration": ("h", [1, 2, 4, 6, 9, 12], MIST),
    "dominant": ("", [0, 1, 2, 3], ["#263846", "#85c5ff", "#fcba71", "#55d9b3"]),
    "humidity": ("%", [30, 55, 75, 90, 100], AIR),
    "spread": ("°C", [0, 2, 5, 10, 20], AIR[::-1]),
    "speed": ("m/s", [0, 2, 4, 8, 15], AIR),
    "direction": ("°", [0, 90, 180, 270, 360], ["#66ddf5", "#89db96", "#ffd080", "#ce9efa", "#66ddf5"]),
    "immersion": ("%", [0, 100], ["#254054", "#c5faf3"]),
    "support": ("%", [0, 25, 50, 75, 100], AIR),
    "inversion": ("%", [0, 25, 50, 75, 100], AIR),
    "adjustment": ("°C", [-10, -5, 0, 5, 10], ["#296ca2", "#62cde6", "#f2f4dc", "#e7bb67", "#c76646"]),
    "liquid": ("g/kg", [0, .01, .05, .1, .5], AIR),
    "agreement": ("", list(range(7)), ["#233842", "#edab58", "#bd88ed", "#59f4d0", "#99703e", "#815793", "#66737d"]),
    **{key: ("%", [0, 25, 50, 75, 100], AIR) for key in ("cloud", "cold", "exposure", "lift")},
}
FOLDER = "regional/fog"
_LOCK = threading.RLock()
_JOBS = threading.Lock()
_RUNNING = set()
WORLD = 65536


def _scales():
    # Keep the archive list available on installations without NumPy.
    try:
        from atmosphere import SCALES as weather
    except ImportError:
        return SCALES
    return {**SCALES, **weather}


def status(root):
    from fog_cerra import archive_status
    from fog_jobs import BASE, job, published, scope
    key, _, _ = scope(root, "")
    cerra, _, _ = archive_status(root)
    overview = dict(scope=key, cerra=cerra, job=job(root),
                    history=published(root / BASE / key, cerra["revision"], root=root) or {"ready": False})
    folder = root / FOLDER
    files = [folder / name for name in ("terrain.npz", "weather.npz")]
    ready = all(p.is_file() for p in files)
    data = read_record(folder / "progress.json")
    with _JOBS:
        busy = root in _RUNNING
    if not busy and (folder / "import.lock").exists():
        try:
            with preparation_lock(folder / "import"):
                pass
        except PreparationBusy:
            busy = True
    if ready:
        import importlib.util
        if not all(importlib.util.find_spec(m) for m in ("PIL", "numpy")):
            data = {"error": "Install NumPy and Pillow in the viewer Python environment, then restart."}
            ready = False
    revision = _revision(root) if ready else ""
    return dict(data, overview=overview, ready=ready, busy=busy, revision=revision, scales={
        q: {"unit": unit, "legend": [
            {"text": LABELS[v] if q == "dominant" else str(v), "color": c}
            for v, c in zip(values, colors)]}
        for q, (unit, values, colors) in _scales().items()})


def _revision(root):
    stamps = [(root / FOLDER / name).stat().st_mtime_ns for name in ("terrain.npz", "weather.npz")]
    return hashlib.sha256(repr(("v1", stamps, sorted(active(root)))).encode()).hexdigest()[:12]


def start(root):
    from eco_api import worker
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    with _JOBS:
        if root in _RUNNING:
            raise ValueError("Fog preparation is already running.")
        _RUNNING.add(root)

    def launch():
        try:
            with preparation_lock(folder / "import"):
                try:
                    write_record(folder / "progress.json", {"message": "Opening the regional terrain"})
                    result = worker(root, "fog-prepare", {})
                    write_record(folder / "progress.json", dict(result, message="Weather and terrain ready"))
                except Exception as error:
                    write_record(folder / "progress.json", {"error": str(error)[:250]})
        except PreparationBusy:
            pass
        finally:
            with _JOBS:
                _RUNNING.discard(root)
    threading.Thread(target=launch, daemon=True).start()
    return status(root)


def _range(first, last):
    start, end = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
    if not 2021 <= start.year <= end.year <= 2025 or end < start:
        raise ValueError("Choose dates from 2021 through 2025 in order.")
    return start.isoformat(), end.isoformat()


def parse(asset, local=False):
    match = re.fullmatch(r"fog-([a-f0-9]{12})-([a-z]+)-([a-z]+)-(\d{8})-(\d{8})-([0-9a-f]{1,3})-(\d{1,2})-(\d{1,4})-(\d{1,4})", asset)
    if not match:
        raise ValueError("Unknown fog map.")
    revision, mechanism, quantity, first, last, mask, hour, base, top = match.groups()
    months = [m + 1 for m in range(12) if int(mask, 16) & (1 << m)]
    first, last = _range(first, last)
    if (mechanism not in TYPES or quantity not in SCALES or quantity == "agreement" or not months
            or int(hour) > (50 if local and first == last else 24)
            or (not local and quantity in ("support", "inversion", "adjustment", "liquid"))
            or not 0 <= int(base) < int(top) <= 5000):
        raise ValueError("Choose valid fog map settings.")
    return revision, dict(type=mechanism, quantity=quantity, first=first, last=last,
                          months=months, hour=int(hour), base=int(base), top=int(top))


@lru_cache(maxsize=1)
def _load(root, revision):
    import numpy as np
    folder = root / FOLDER
    with np.load(folder / "weather.npz", allow_pickle=False) as source:
        weather = {k: source[k] for k in ("t", "d", "u", "v", "low", "cloud", "solar", "lat", "lon")}
    with np.load(folder / "terrain.npz", allow_pickle=False) as terrain:
        use = np.isin(terrain["town"], active(root))
        cells = {key: terrain[key][use] for key in terrain.files}
    if not len(cells["x"]):
        raise ValueError("Select mainland municipalities with prepared terrain.")
    dist = ((cells["lat"][:, None] - weather["lat"]) ** 2 +
            ((cells["lon"][:, None] - weather["lon"]) * .8) ** 2)
    cells["weather"] = np.argmin(dist, axis=1)
    return weather, cells


def _index(cells, lon, lat):
    import numpy as np
    if not -5 < lon < -1 or not 35 < lat < 39:
        return None
    if "lookup" in cells:
        world = 256 << 13
        x = int((lon + 180) * world / 360) - int(cells["x0"])
        y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * world / 2) - int(cells["y0"])
        lut = cells["lookup"]
        if 0 <= y < lut.shape[0] and 0 <= x < lut.shape[1] and lut[y, x] >= 0:
            return int(lut[y, x])
        return None
    x = int((lon + 180) * WORLD / 360)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * WORLD / 2)
    matches = np.flatnonzero((cells["x"] == x) & (cells["y"] == y))
    return int(matches[0]) if matches.size else None


def profile(root, body, ecology=False):
    source = body.get("source", "cerra")
    if source == "cerra":
        if not ecology:
            from fog_reader import profile as history
            return history(root, body)
        # The ecology worker validates the point against the current municipalities.
        # Its vegetation and rain measurements are independent of the ERA5 reference.
        from eco_api import worker
        first, last = _range(body["first"], body["last"])
        if body.get("roiId"):
            return worker(root, "fog-ecology", dict(region=body["roiId"], first=first, last=last))
        return worker(root, "fog-ecology", dict(lon=float(body["lon"]), lat=float(body["lat"]), first=first, last=last))
    if source != "legacy":
        raise ValueError("Choose CERRA history or the ERA5 reference for a fog profile.")
    lon, lat = float(body["lon"]), float(body["lat"])
    first, last = _range(body["first"], body["last"])
    kind = body["type"]
    if kind not in TYPES:
        raise ValueError("Choose a fog type.")
    with _LOCK:
        weather, cells = _load(root, _revision(root))
    i = _index(cells, lon, lat)
    if i is None:
        raise ValueError("Choose a location inside the active mainland area.")
    if ecology:
        from eco_api import worker
        return worker(root, "fog-ecology", dict(lon=lon, lat=lat, first=first, last=last))
    import fog_model
    point = {k: v[i:i+1] for k, v in cells.items()}
    result = fog_model.profile(weather, point, dict(type=kind, first=first, last=last,
        months=list(range(1, 13)), hour=24, quantity="frequency", base=900, top=1500))
    return dict(result, **{key: float(cells[key][i]) for key in ("height", "aspect", "slope")})


def _map(root, asset):
    if asset.startswith(("fog-h2-", "fog-f2-", "fog-a2-")):
        return _render(root, asset)
    revision, _ = parse(asset)
    if revision != _revision(root):
        raise ValueError("The study area or fog data changed. Reload the archive.")
    return _render(root, asset)


@lru_cache(maxsize=16)
def _render(root, asset):
    import numpy as np
    import fog_model
    from PIL import Image
    if asset.startswith("fog-a2-"):
        from atmosphere import resolve
        cells, values, quantity = resolve(root, asset)
    elif asset.startswith(("fog-h2-", "fog-f2-")):
        from fog_reader import resolve
        cells, values, quantity = resolve(root, asset)
    else:
        revision, options = parse(asset)
        weather, cells = _load(root, revision)
        values = fog_model.values(weather, cells, options)
        quantity = options["quantity"]
    _, levels, colors = _scales()[quantity]
    colors = np.array([list(bytes.fromhex(c[1:])) for c in colors])
    rgba = np.zeros((len(values), 4), dtype="uint8")
    good = np.isfinite(values)
    for channel in range(3):
        rgba[good, channel] = np.interp(values[good], levels, colors[:, channel])
    rgba[good, 3] = 255
    if "lookup" in cells:
        lookup = cells["lookup"]
        data = np.vstack((rgba, np.zeros((1, 4), dtype="uint8")))[lookup]
        return (Image.fromarray(data), int(cells["x0"]), int(cells["y0"]), values, cells, quantity)
    x, y = cells["x"], cells["y"]
    x0, y0 = int(x.min()), int(y.min())
    data = np.zeros((int(y.max()) - y0 + 1, int(x.max()) - x0 + 1, 4), dtype="uint8")
    data[y - y0, x - x0] = rgba
    return (Image.fromarray(data), x0, y0, values, cells, quantity)


def tile(root, asset, zoom, x, y):
    import io
    from PIL import Image
    if not 5 <= zoom <= 13 or asset == "fog-empty":
        return None
    with _LOCK:
        image, x0, y0, _, cells, _ = _map(root, asset)
    step = ((256 << 13) if "lookup" in cells else WORLD) / (1 << zoom)
    left, top = x * step - x0, y * step - y0
    if left >= image.width or top >= image.height or left + step <= 0 or top + step <= 0:
        return None
    tile = image.transform((256, 256), Image.Transform.EXTENT, (left, top, left+step, top+step))
    out = io.BytesIO()
    tile.save(out, format="PNG", compress_level=2)
    return out.getvalue()


def pixel(root, body):
    if body["asset"] == "fog-empty":
        return {"available": False, "asset": body["asset"]}
    lon, lat = float(body["lon"]), float(body["lat"])
    with _LOCK:
        _, _, _, values, cells, quantity = _map(root, body["asset"])
    index = _index(cells, lon, lat)
    if index is None or not math.isfinite(values[index]):
        return {"available": False, "asset": body["asset"]}
    labels = LABELS if quantity == "dominant" else []
    if quantity == "agreement":
        from fog_reader import AGREEMENT
        labels = AGREEMENT
    notes = []
    if "inside" in cells:
        from fog_reader import inspect
        notes = inspect(root, body["asset"], index, cells)
    if body["asset"].startswith("fog-a2-"):
        from atmosphere import parse as parse_weather
        opts = parse_weather(body["asset"])
        notes.append("IGN · terrain index" if opts["field"] == "cold" else {
            "grid": "CERRA · nearest saved weather cell", "blend": "CERRA · interpolated weather",
            "terrain": "CERRA · terrain estimate"}[opts["mode"]])
        if opts["level"] and opts["field"] not in ("cold", "exposure", "lift", "inversion"):
            notes.append(f'{opts["level"]} m above ' + ("local ground" if opts["mode"] == "terrain" else "model ground"))
        if opts["aggregation"] in ("above", "below"):
            unit = _scales()["atm"+opts["field"]][0]
            notes.append(f'Valid hours {opts["aggregation"]} {opts["threshold"]:g} {unit}')
    return dict(available=True, lon=lon, lat=lat, width=1, height=1, x=[.5, 1e7, 0, 0, 0, 0],
                y=[.5, 0, 1e7, 0, 0, 0], unit=_scales()[quantity][0], asset=body["asset"],
                labels=dict(enumerate(labels)), fogDetails=notes,
                values=[int(values[index]) if labels else float(values[index])])
