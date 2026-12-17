"""Terrain support for the fog worker. The ROI uses the regional IGN grid itself."""
import numpy as np
from archive import read_record
from regional_terrain import current


def _relief(dem, row, col, height, missing):
    # Same 2 km neighbourhood as the regional grid. Include near obstructions
    # for shelter, but don't overweight the closest samples in the relief mean.
    barrier = np.zeros_like(height)
    valid = np.zeros_like(height)
    relief = np.zeros_like(height)
    count = np.zeros_like(height)
    for dx, dy in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)):
        horizon = np.full_like(height, np.nan)
        for metres in (30, 90, 180, 500, 1000, 1500, 2000):
            step = round(metres / (30 * np.hypot(dx, dy)))
            r, c = row + dy * step, col + dx * step
            seen = (r >= 0) & (r < dem.shape[0]) & (c >= 0) & (c < dem.shape[1])
            z = dem[np.where(seen, r, 0), np.where(seen, c, 0), 0]
            diff = np.where(seen & (z != missing), z - height, np.nan)
            if metres >= 500:
                relief += np.nan_to_num(diff)
                count += np.isfinite(diff)
            horizon = np.fmax(horizon, diff / (step * 30 * np.hypot(dx, dy)))
        valid += np.isfinite(horizon)
        barrier += np.nan_to_num(np.clip(horizon / .35, 0, 1))
    return np.clip(relief / np.maximum(count, 1) / 150, 0, 1), 1 - barrier / np.maximum(valid, 1)


def grid(root, geometry, ids, stage):
    if not geometry:
        from fog_prepare import terrain
        path = root / "regional/fog/terrain.npz"
        if not path.exists():
            terrain(root, stage)
        with np.load(path) as data:
            use = np.isin(data["town"], ids) & (data["lat"] >= 36.5)
            if not use.any():
                raise ValueError("Select mainland municipalities with prepared terrain.")
            cells = {key: data[key][use] for key in data.files if key != "town"}
            cells["inside"] = np.ones(use.sum(), bool)
            return cells
    from shapely import contains_xy, union_all, prepare
    from shapely.geometry import shape
    from shapely.ops import transform
    from pyproj import Transformer
    from regional_base_weather import mainland_towns
    stage("Finding 30 m terrain inside the saved polygon and its 1 km surroundings", 0, 1)
    folder = current(root)
    if not folder or not (folder / "terrain.bin").is_file():
        raise ValueError("Prepare regional terrain before refining a fog map.")
    meta = read_record(folder / "terrain.json")
    west, _, _, north = meta["bounds"]
    rows, cols = meta["height"], meta["width"]
    dem = np.memmap(folder / "terrain.bin", mode="r", dtype="<u2", shape=(rows, cols, 3))
    project = Transformer.from_crs(4326, meta["epsg"], always_xy=True).transform
    inverse = Transformer.from_crs(meta["epsg"], 4326, always_xy=True).transform
    mainland = union_all(list(mainland_towns(root, ids).values()))
    roi = transform(project, shape(geometry).intersection(mainland))
    if roi.is_empty or not roi.area:
        raise ValueError("This region is outside the active mainland municipalities.")
    ring = roi.buffer(1000, quad_segs=64)
    left, bottom, right, top = ring.bounds
    r0, r1 = max(0, int((north - top)//30)), min(rows, int((north - bottom)//30)+1)
    c0, c1 = max(0, int((left - west)//30)), min(cols, int((right - west)//30)+1)
    if (r1-r0)*(c1-c0) > 2_000_000:
        raise ValueError("Use a smaller saved region for the 30 m map.")
    row, col = np.mgrid[r0:r1, c0:c1]
    x, y = west + 30*col + 15, north - 30*row - 15
    prepare(ring)
    prepare(roi)
    prepare(mainland)
    take = contains_xy(ring, x, y) & (dem[row, col, 0] != meta["missing"])
    lon, lat = inverse(x[take], y[take])
    use = contains_xy(mainland, lon, lat)
    inside = contains_xy(roi, x[take], y[take])
    order = np.r_[np.flatnonzero(use & inside), np.flatnonzero(use & ~inside)]
    if not np.any(use & inside):
        raise ValueError("No valid 30 m cell centre lies inside this polygon. Enlarge it and retry.")
    r, c = row[take][order], col[take][order]
    z, slope, aspect = dem[r, c].astype("f").T
    cold, exposure = _relief(dem, r, c, z, meta["missing"])
    cells = dict(inside=inside[order], lon=lon[order], lat=lat[order], height=z, slope=slope/10,
                 aspect=aspect/10, cold=cold, exposure=exposure)
    # Exact inverse mapping for display, including multiple web pixels per
    # terrain cell. The lookup is shared by all times and both providers.
    native = np.full(row.shape, -1, "i4")
    native[r-r0, c-c0] = np.arange(len(r))
    world = 256 << 13
    px = (cells["lon"]+180)*world/360
    py = (1-np.arcsinh(np.tan(np.radians(cells["lat"])))/np.pi)*world/2
    x0, y0 = int(px.min())-3, int(py.min())-3
    xs = np.arange(x0, int(px.max())+4)
    ys = np.arange(y0, int(py.max())+4)
    lookup = np.full((len(ys), len(xs)), -1, "i4")
    for start in range(0, len(ys), 128):
        gx, gy = np.meshgrid(xs+.5, ys[start:start+128]+.5)
        u, v = project(gx*360/world-180, np.degrees(np.arctan(np.sinh(np.pi*(1-2*gy/world)))))
        i, j = ((north-v)//30).astype(int)-r0, ((u-west)//30).astype(int)-c0
        ok = (i >= 0) & (i < row.shape[0]) & (j >= 0) & (j < row.shape[1])
        lookup[start:start+128][ok] = native[i[ok], j[ok]]
    return dict(cells, lookup=lookup, x0=x0, y0=y0)
