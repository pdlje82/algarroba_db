"""Local fog terrain. The viewer can estimate the work without GIS libraries.

Use the regional IGN checkpoints at their native spacing. Never derive fine
heights from a rendered tile, the 20 m context or the 30 m analysis surface.
"""
import math
from pathlib import Path
import re

from archive import read_record
from regional_terrain import current

EPSG = 25830
MAX_CELLS = 100_000
MAX_WINDOW = 2_000_000
DISTANCES = (30, 90, 180, 500, 1000, 1500, 2000)
SOURCE = {5: "IGN MDT05 · native 5 m", 30: "IGN MDT05 · 30 m average"}
TILE = re.compile(r"5-(\d+)-(\d+)-(\d+)-(\d+)\.tif")
SMALLER = "Choose a smaller region for local fog, up to 100,000 terrain centres."
PREPARE = "Prepare regional IGN terrain before calculating local fog."


def _validate(geometry, metres):
    if metres not in (5, 30) or type(metres) is not int:
        raise ValueError("Choose 5 m or 30 m terrain.")
    if not isinstance(geometry, dict) or geometry.get("type") != "Polygon":
        raise ValueError("Choose a saved region for local fog.")
    try:
        ring, = geometry["coordinates"]
        if not (4 <= len(ring) <= 1001 and ring[0] == ring[-1]
                and all(-180 <= x <= 180 and -90 <= y <= 90 for x, y in ring)):
            raise ValueError()
    except (TypeError, KeyError, ValueError):
        raise ValueError("Choose a valid closed region.") from None
    return ring


def _tiles(folder):
    for path in sorted((folder / "heights").glob("5-*.tif")):
        match = TILE.fullmatch(path.name)
        if match and path.is_file():
            yield path, tuple(map(int, match.groups()))


def estimate(root, geometry, metres):
    """Approximate before clipping. The worker checks exact counts after projection."""
    ring = _validate(geometry, metres)
    lon, lat = ring[0]
    scale = 111320 * math.cos(math.radians(lat))
    points = [((x-lon)*scale, (y-lat)*111000) for x, y in ring]
    area = abs(sum(x*v-y*u for (x, y), (u, v) in zip(points, points[1:]))) / 2
    count = round(area / metres**2)
    folder = current(Path(root))
    meta = read_record(folder / "terrain.json") if folder else {}
    blocked = ""
    if not area:
        blocked = "Choose a region enclosing some land."
    elif count > MAX_CELLS:
        blocked = SMALLER
    elif (not meta.get("revision") or meta.get("source") != "IGN MDT05"
          or (metres == 5 and not next(_tiles(folder), None))
          or (metres == 30 and not (folder / "terrain.bin").is_file())):
        blocked = PREPARE
    return dict(cells=max(1, count), areaM2=round(area), maxCells=MAX_CELLS, blocked=blocked,
                estimatedBytes=0, resolution=metres, source=SOURCE[metres], terrainRevision=meta.get("revision"))


def _check(cancelled):
    if cancelled():
        raise InterruptedError("Local fog preparation cancelled.")


def _heights(folder, bounds, stage, cancelled):
    """Read exactly aligned, original 5 m checkpoints, with a 2 km relief margin."""
    import numpy as np
    from osgeo import gdal
    from terrain_dem import _read_block
    west, south, east, north = bounds
    margin = max(DISTANCES)
    left, top = west - margin, north + margin
    right, bottom = east + margin, south - margin
    dem = np.full(((top-bottom)//5, (right-left)//5), np.nan, "f")
    blocks = [(path, extent) for path, extent in _tiles(folder)
              if extent[0] < right and extent[2] > left and extent[3] > bottom and extent[1] < top]
    used = []
    for path, extent in blocks:
        w, s, e, n = extent
        _check(cancelled)
        if any(v % 5 for v in extent) or not (0 < e-w <= 4000 and 0 < n-s <= 4000):
            raise ValueError("Unexpected 5 m tile bounds. " + PREPARE)
        stage("Reading original IGN 5 m heights", len(used), len(blocks))
        try:
            with gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff"]) as src:
                band = src.GetRasterBand(1)
                if (band.GetDescription() != "IGN MDT05" or band.GetUnitType() != "m"
                        or band.GetScale() not in (None, 1) or band.GetOffset() not in (None, 0)):
                    raise ValueError("Expected IGN MDT05 heights in metres.")
                heights = _read_block(src, extent, 5)
        except (RuntimeError, AttributeError, TypeError, ValueError) as error:
            raise ValueError(f"Cannot verify {path.name}. " + PREPARE) from error
        i, j = max(w, left), min(n, top)
        h, b = (j-max(s, bottom))//5, (min(e, right)-i)//5
        row, col = (top-j)//5, (i-left)//5
        r, c = (n-j)//5, (i-w)//5
        dem[row:row+h, col:col+b] = heights[r:r+h, c:c+b]
        used.append(path.name)
    return dem, used


def _gradient(dem, row, col):
    """Least-squares plane over 5 x 5 native cells. Avoid jagged slopes from integer heights."""
    import numpy as np
    south = np.zeros(len(row), "f")
    east = np.zeros_like(south)
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            values = dem[row+dy, col+dx]
            if not np.isfinite(values).all():
                raise ValueError("The region lacks complete original 5 m heights. " + PREPARE)
            south += dy * values
            east += dx * values
    # Sum of squared offsets for either axis is 5 rows x (4+1+0+1+4).
    slope = np.degrees(np.arctan(np.hypot(south, east) / (50 * 5)))
    aspect = np.degrees(np.arctan2(-east, south)) % 360
    return slope, np.where(slope == 0, 0, aspect)


def _relief(dem, row, col, height, cancelled):
    """Use the reference distances in metres, with missing tile edges left out."""
    import numpy as np
    barrier = np.zeros_like(height)
    valid = np.zeros_like(height)
    relief = np.zeros_like(height)
    count = np.zeros_like(height)
    for dx, dy in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)):
        _check(cancelled)
        rise = np.full_like(height, np.nan)
        spacing = 5 * math.hypot(dx, dy)
        for metres in DISTANCES:
            step = round(metres / spacing)
            diff = dem[row + dy*step, col + dx*step] - height
            if metres >= 500:
                count += np.isfinite(diff)
                relief += np.nan_to_num(diff)
            rise = np.fmax(rise, diff / (step * spacing))
        valid += np.isfinite(rise)
        barrier += np.nan_to_num(np.clip(rise / .35, 0, 1))
    cold = np.clip(relief / np.maximum(count, 1) / 150, 0, 1)
    exposure = 1 - barrier / np.maximum(valid, 1)
    return cold, exposure, int(np.count_nonzero(count < 32))


def grid(root, geometry, ids, metres, stage, cancelled):
    """Return only cell centres in the ROI and active mainland. x,y are in EPSG:25830."""
    import numpy as np
    from pyproj import Transformer
    from shapely import contains_xy, prepare, union_all
    from shapely.geometry import shape
    from shapely.ops import transform
    from regional_base_weather import mainland_towns
    from fog_grid import _relief as reference_relief

    _check(cancelled)
    _validate(geometry, metres)
    root = Path(root)
    folder = current(root)
    if not folder:
        raise ValueError(PREPARE)
    meta = read_record(folder / "terrain.json")
    if (meta.get("epsg") != EPSG or meta.get("resolution") != 30
            or meta.get("source") != "IGN MDT05" or not meta.get("revision")):
        raise ValueError(PREPARE)
    stage(f"Finding {metres} m terrain inside the saved region", 0, 1)
    poly = shape(geometry)
    if not poly.is_valid:
        raise ValueError("Choose a valid region without crossing edges.")
    mainland = union_all(list(mainland_towns(root, ids).values()))
    project = Transformer.from_crs(4326, EPSG, always_xy=True).transform
    inverse = Transformer.from_crs(EPSG, 4326, always_xy=True).transform
    roi = transform(project, poly.intersection(mainland))
    if roi.is_empty or not roi.area:
        raise ValueError("This region is outside the active mainland municipalities.")
    left, bottom, right, top = roi.bounds
    west, south = (math.floor(v / metres)*metres for v in (left, bottom))
    east, north = (math.ceil(v / metres)*metres for v in (right, top))
    bounds = [west, south, east, north]
    width, height = (east-west)//metres, (north-south)//metres
    if width*height > MAX_WINDOW:
        raise ValueError(SMALLER)
    prepare(roi)
    prepare(mainland)
    xs = west + (np.arange(width) + .5)*metres
    ys = north - (np.arange(height) + .5)*metres
    row, col = np.nonzero(contains_xy(roi, xs[None, :], ys[:, None]))
    if not len(row):
        raise ValueError(f"No {metres} m terrain centre falls in this region. Enlarge it and retry.")
    if len(row) > MAX_CELLS:
        raise ValueError(SMALLER)
    x, y = xs[col], ys[row]
    lon, lat = inverse(x, y)
    keep = contains_xy(mainland, lon, lat)
    provenance = dict(terrainRevision=meta["revision"], sourceUrl="https://servicios.idee.es/wcs-inspire/mdt",
                      coverage="Elevacion25830_5", surveyDate=None, distancesM=list(DISTANCES),
                      directions=8, poolingDepthM=150, shelterGradient=.35)
    caveats = [
        "Bare ground only. Trees and buildings are absent. The terrain survey date is unknown.",
        "Cold-air pooling compares heights 500–2,000 m away. A 150 m hollow scores 100%.",
        "Shelter uses eight directions from 30 m to 2 km. A rise of 35 m in 100 m blocks one direction.",
    ]
    _check(cancelled)
    if metres == 30:
        # Exactly the same raster and relief calculation as fog_grid.grid.
        ox, _, _, oy = meta["bounds"]
        r, c = row + (oy-north)//30, col + (west-ox)//30
        dem = np.memmap(folder / "terrain.bin", mode="r", dtype="<u2",
                        shape=(meta["height"], meta["width"], 3))
        keep &= (r >= 0) & (r < dem.shape[0]) & (c >= 0) & (c < dem.shape[1])
        keep[keep] &= dem[r[keep], c[keep], 0] != meta["missing"]
        r, c = r[keep], c[keep]
        z, slope, aspect = dem[r, c].astype("f").T
        slope, aspect = slope/10, aspect/10
        cold, exposure = reference_relief(dem, r, c, z, meta["missing"])
        provenance.update(gradientSpanM=60)
        caveats.append("Heights average the 5 m grid. Slope uses differences over 60 m. Regional edges limit shelter estimates.")
    else:
        dem, used = _heights(folder, bounds, stage, cancelled)
        r, c = row[keep] + max(DISTANCES)//5, col[keep] + max(DISTANCES)//5
        z = dem[r, c]
        stage("Fitting local slopes and checking nearby ridges", 0, 1)
        slope, aspect = _gradient(dem, r, c)
        cold, exposure, partial = _relief(dem, r, c, z, cancelled)
        provenance.update(tiles=used, gradientWindowM=25, incompleteReliefCells=partial)
        caveats.append("Slope uses a 25 m square to reduce the effect of rounded heights.")
        if partial:
            caveats.append(f"{partial:,} cells lack some surrounding heights. Pooling uses the available samples.")
    _check(cancelled)
    if not len(z):
        raise ValueError(f"No valid {metres} m terrain centre falls in this region. Enlarge it and retry.")
    cells = dict(x=x[keep], y=y[keep], lon=lon[keep], lat=lat[keep], height=z, slope=slope,
                 aspect=aspect, cold=cold, exposure=exposure, inside=np.ones(len(z), bool))
    metadata = dict(source=SOURCE[metres], resolution=metres, epsg=EPSG, bounds=bounds,
                    width=width, height=height, cells=len(z), caveats=caveats, provenance=provenance)
    return cells, metadata
