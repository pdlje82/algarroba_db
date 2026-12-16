"""Read the indexed municipal PTI archive using only the viewer's runtime dependencies."""

from array import array
from contextlib import closing
from functools import lru_cache
from io import BytesIO
import json
from math import asinh, isfinite, pi, radians, tan
from pathlib import Path
import sys
import zlib

from andarax_boundary import inside
from archive import readonly
from analysis_progress import report

ARCHIVE = Path("regional/rain/pti.sqlite")


def _version(path):
    stamp = path.stat()
    return path, stamp.st_mtime_ns, stamp.st_size


@lru_cache(maxsize=3)
def _metadata(version):
    with closing(readonly(version[0])) as db:
        return json.loads(db.execute("SELECT json FROM metadata").fetchone()[0])


def status(root):
    path = Path(root) / ARCHIVE
    if not path.is_file():
        return {"ready": False, "ids": [], "periods": {}, "revision": ""}
    return {"ready": True, **_metadata(_version(path))}


def _selection(version, ids, cadence):
    meta = _metadata(version)
    if cadence not in meta["periods"]:
        raise ValueError("Choose a prepared rainfall interval.")
    selected = set(ids)
    if not selected:
        raise ValueError("Select one or more municipalities.")
    return tuple(sorted(selected.intersection(meta["ids"]))), sorted(selected.difference(meta["ids"]))


def _unpack(raw):
    values = array("f")
    values.frombytes(zlib.decompress(raw))
    if sys.byteorder != "little":
        values.byteswap()
    return values


def _row(day, amount, supported, area):
    valid = isfinite(amount) and supported > 0
    return {"date": day, "rain": round(amount, 6) if valid else None,
            "coverage": round(100 * supported / area, 3) if valid else 0}


def history(root, ids, cadence="monthly", compare=False):
    """Combine municipality means by supported surface area. Never sum spatial rainfall."""
    version = _version(Path(root) / ARCHIVE)
    codes, missing = _selection(version, ids, cadence)
    with closing(readonly(version[0])) as db:
        days = [d for d, in db.execute("SELECT day FROM frames WHERE cadence=? ORDER BY day", (cadence,))]
        areas = {}
        amounts = {}
        for code, area, supported, values in db.execute(
                "SELECT id, area, supported, amounts FROM means JOIN geography USING(id) WHERE cadence=?",
                (cadence,)):
            if code in codes:
                areas[code] = (area, supported)
                amounts[code] = _unpack(values)
    area = sum(a for a, _ in areas.values())
    support = sum(s for _, s in areas.values())
    available = support > 0 and not missing and len(areas) == len(codes)
    series = []
    unit = "days" if cadence == "daily" else "months"
    for i, day in enumerate(days):
        if i % 128 == 0:
            report("Combining rainfall totals", i, len(days), unit)
        value = (sum(amounts[code][i] * w for code, (_, w) in areas.items() if w) / support
                 if available else float("nan"))
        series.append(_row(day, value, support, area))
    comparisons = {}
    if compare:
        for i, (code, values) in enumerate(amounts.items()):
            report("Organising local histories", i, len(amounts), "municipalities")
            a, w = areas[code]
            comparisons[code] = [_row(day, amount, w, a) for day, amount in zip(days, values, strict=True)]
    return {"series": series, "municipalities": comparisons, "missing": missing,
            "coverage": round(100 * support / area, 3) if available else 0}


@lru_cache(maxsize=128)
def _values(version, day, cadence):
    with closing(readonly(version[0])) as db:
        record = db.execute("SELECT amounts FROM frames WHERE cadence=? AND day=?", (cadence, day)).fetchone()
        if record is None:
            raise ValueError("No municipal rainfall map for that date.")
        return _unpack(record[0])


@lru_cache(maxsize=3)
def _polygons(version):
    shapes = {}
    with closing(readonly(version[0])) as db:
        for code, raw in db.execute("SELECT id, polygons FROM geography"):
            shape = json.loads(raw)
            polygons = shape["coordinates"]
            shapes[code] = [polygons] if shape["type"] == "Polygon" else polygons
    return shapes


def sample(root, ids, date, cadence, lon, lat):
    version = _version(Path(root) / ARCHIVE)
    codes, _ = _selection(version, ids, cadence)
    index = _point_index(version, codes, lon, lat)
    if index is None:
        return None
    value = _values(version, date, cadence)[index]
    return value if isfinite(value) else None


def _point_index(version, codes, lon, lat):
    return _native_index(version, tuple(codes), lon, lat)


@lru_cache(maxsize=256)
def _native_index(version, codes, lon, lat):
    """Cache the selected land mask check across dates for a fixed probe."""
    grid = _metadata(version)["grid"]
    x, y = (lon - grid["west"]) / grid["step"], (grid["north"] - lat) / grid["step"]
    if not (0 <= x < grid["width"] and 0 <= y < grid["height"]):
        return None
    shapes = _polygons(version)
    if not any(inside((lon, lat), outer) and not any(inside((lon, lat), ring) for ring in holes)
               for code in codes for outer, *holes in shapes[code]):
        return None
    return int(y) * grid["width"] + int(x)


def spatial_history(root, ids, geometry, cadence="monthly"):
    """Evaluate markers in the viewer. Use the QGIS worker for polygon intersections."""
    from eco_api import worker
    if not isinstance(geometry, dict) or geometry.get("type") not in {"Point", "Polygon", "MultiPolygon"}:
        raise ValueError("Select a saved probe, a region or a wildfire.")
    if geometry["type"] != "Point":
        return worker(root, "regional-rain-shape", {"ids": list(ids), "geometry": geometry, "cadence": cadence})
    position = geometry.get("coordinates")
    if (not isinstance(position, list) or len(position) != 2 or
            any(type(n) not in (int, float) or not isfinite(n) for n in position)):
        raise ValueError("Invalid probe position.")
    version = _version(Path(root) / ARCHIVE)
    codes, missing = _selection(version, ids, cadence)
    index = _point_index(version, codes, *position)
    if index is None:
        raise ValueError("Choose a point in the active municipalities with prepared rainfall.")
    with closing(readonly(version[0])) as db:
        total, = db.execute("SELECT count(*) FROM frames WHERE cadence=?", (cadence,)).fetchone()
        frames = db.execute("SELECT day, amounts FROM frames WHERE cadence=? ORDER BY day", (cadence,))
        rows = []
        for i, (day, raw) in enumerate(frames):
            if i % 128 == 0:
                report("Reading rainfall at the probe", i, total, "days" if cadence == "daily" else "months")
            rows.append(_row(day, _unpack(raw)[index], 1, 1))
    return {"series": rows, "municipalities": {}, "missing": missing,
            "coverage": 100 if any(row["rain"] is not None for row in rows) else 0}


def _mx(lon):
    return (lon + 180) / 360


def _my(lat):
    return (1 - asinh(tan(radians(lat))) / pi) / 2


@lru_cache(maxsize=3)
def _world(version):
    return world_polygons(_polygons(version))


def world_polygons(shapes):
    result = {}
    for code, polygons in shapes.items():
        result[code] = []
        for polygon in polygons:
            rings = [[(_mx(lon), _my(lat)) for lon, lat in ring] for ring in polygon]
            xs, ys = zip(*rings[0])
            result[code].append(((min(xs), min(ys), max(xs), max(ys)), rings))
    return result


@lru_cache(maxsize=192)
def _mask(version, codes, z, x, y):
    return world_mask(_world(version), codes, z, x, y)


def world_mask(world, codes, z, x, y):
    from PIL import Image, ImageDraw, ImageChops
    span = 2 ** z
    mask = Image.new("L", (256, 256), 0)
    draw = ImageDraw.Draw(mask)
    for code in codes:
        for (left, top, right, bottom), rings in world[code]:
            if right * span < x or left * span > x + 1 or bottom * span < y or top * span > y + 1:
                continue
            # Fill holes on a private surface so enclaves from other municipalities survive.
            if len(rings) > 1:
                part = Image.new("L", mask.size, 0)
                pen = ImageDraw.Draw(part)
            else:
                pen = draw
            for i, ring in enumerate(rings):
                pen.polygon([((px * span - x) * 256, (py * span - y) * 256) for px, py in ring],
                            fill=0 if i else 255)
            if len(rings) > 1:
                mask = ImageChops.lighter(mask, part)
                draw = ImageDraw.Draw(mask)
    return mask


def _colour(amount, palette):
    for (a, ac), (b, bc) in zip(palette, palette[1:]):
        if amount <= b:
            fraction = max(0, (amount - a) / (b - a))
            return tuple(round(left + fraction * (right - left))
                         for left, right in zip(bytes.fromhex(ac[1:]), bytes.fromhex(bc[1:])))
    return tuple(bytes.fromhex(palette[-1][1][1:]))


def render_tile(root, ids, date, cadence, z, x, y):
    """Rasterise each native grid square once, clipping to selected municipal polygons."""
    if not 0 <= z <= 22 or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise ValueError("Invalid rainfall tile.")
    version = _version(Path(root) / ARCHIVE)
    codes, _ = _selection(version, ids, cadence)
    metadata = _metadata(version)
    grid = metadata["grid"]
    palette = metadata["periods"][cadence]["palette"]
    values = _values(version, date, cadence)
    return render_grid(version, codes, grid, values, palette, z, x, y)


def render_grid(version, codes, grid, values, palette, z, x, y, uncertain=None):
    from PIL import Image, ImageDraw, ImageChops
    size = 2 ** z
    w, h = grid["width"], grid["height"]
    xs = [round((_mx(grid["west"] + i * grid["step"]) * size - x) * 256) for i in range(w + 1)]
    ys = [round((_my(grid["north"] - i * grid["step"]) * size - y) * 256) for i in range(h + 1)]
    image = Image.new("RGBA", (256, 256))
    if xs[-1] > 0 and ys[-1] > 0 and xs[0] < 256 and ys[0] < 256:
        draw = ImageDraw.Draw(image)
        for row, (top, bottom) in enumerate(zip(ys, ys[1:])):
            if top >= 256 or bottom <= 0 or bottom == top:
                continue
            for col, (left, right) in enumerate(zip(xs, xs[1:])):
                if left >= 256 or right <= 0 or right == left:
                    continue
                index = row * w + col
                amount = values[index]
                if isfinite(amount):
                    colour = _colour(amount, palette)
                    if uncertain is not None and uncertain[index]:
                        colour = tuple(round(.18 * c + .82 * grey) for c, grey in zip(colour, (79, 91, 94)))
                    draw.rectangle((left, top, right - 1, bottom - 1), fill=colour)
        image.putalpha(ImageChops.multiply(image.getchannel("A"), _mask(version, codes, z, x, y)))
    result = BytesIO()
    image.save(result, "PNG")
    return result.getvalue()
