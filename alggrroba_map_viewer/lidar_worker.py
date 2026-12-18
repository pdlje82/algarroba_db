"""Local native IGN survey import and immutable hydrology products. Requires QGIS Python."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import zipfile

import numpy as np
from osgeo import osr, ogr, gdal
from scipy import ndimage as ndi

from archive import write_record, preparation_lock
from lidar_hydrology import GRID, STEP, MIN_AREA, WEIGHTS, TERMS, route, accumulate, terrain, screen
from lidar_local import BASE, MODEL, INDEX, CATALOGUE, TILE

SHEET_ESTIMATE = 110_000_000  # Planning only. Compressed sheet sizes vary.
MARGIN = GRID["margin"]
MAX_GRID = GRID["maxCells"]
MAX_SIDE = GRID["maxSideCells"]


class GridSizeError(ValueError):
    """A complete, user-facing size check containing only grid measurements."""


def check_grid_size(w, h):
    """Check the whole drainage grid before allocating it or looking up sheets."""
    if w*h <= MAX_GRID and max(w, h) <= MAX_SIDE:
        return

    def measure(label, value, limit, unit):
        diff = value - limit
        comparison = f"{label} {value:,.0f} / {limit:,.0f}{unit}"
        if diff <= 0:
            return comparison + " · within limit"
        percent = 100 * diff / limit
        excess = "<0.1%" if percent < 0.1 else f"{percent:,.1f}%"
        return f"{comparison} · {diff:,.0f}{unit} over ({excess})"

    # Keep the shorter side for long, narrow sites. For large sites a
    # square gives one simple target satisfying all three constraints.
    if min(w, h) > math.isqrt(MAX_GRID):
        side = min(MAX_SIDE, math.isqrt(MAX_GRID))*STEP - 2*MARGIN
        tip = f"Try sections under {side:,.0f} m wide and high before margins."
    else:
        target = min(MAX_SIDE, MAX_GRID // min(w, h))*STEP - 2*MARGIN
        fixed, axis = ("height", "wide") if w > h else ("width", "high")
        tip = f"At this {fixed}, aim for under {math.floor(target):,} m {axis} before margins."

    raise GridSizeError("\n".join([
        "Choose a smaller polygon or split this region.",
        f"The {STEP:g} m grid covers the bounding rectangle plus {MARGIN} m on each side.",
        measure("Grid", w*h, MAX_GRID, " cells"),
        measure("Width (east–west)", w*STEP, MAX_SIDE*STEP, " m"),
        measure("Height (north–south)", h*STEP, MAX_SIDE*STEP, " m"),
        tip,
    ]))


def crs(epsg):
    ref = osr.SpatialReference()
    ref.ImportFromEPSG(epsg)
    ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return ref


def grid(geometry):
    shape = ogr.CreateGeometryFromJson(json.dumps(geometry))
    if not shape or shape.GetGeometryName() != "POLYGON" or not shape.IsValid():
        raise ValueError("Choose a valid saved polygon.")
    to_grid = osr.CoordinateTransformation(crs(4326), crs(25830))
    shape.Transform(to_grid)
    x0, x1, y0, y1 = shape.GetEnvelope()
    if not (300000 < x0 < x1 < 800000 and 3900000 < y0 < y1 < 4400000):
        raise ValueError("Choose a mainland region in the study area.")
    left, top = math.floor(x0)-MARGIN, math.ceil(y1)+MARGIN
    w = int((math.ceil(x1)+MARGIN-left)/STEP)
    h = int((top-math.floor(y0)+MARGIN)/STEP)
    check_grid_size(w, h)
    transform = (left, STEP, 0., top, 0., -STEP)
    raster = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
    raster.SetGeoTransform(transform)
    raster.SetProjection(crs(25830).ExportToWkt())
    vector = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = vector.CreateLayer("region", crs(25830), ogr.wkbPolygon)
    f = ogr.Feature(layer.GetLayerDefn())
    f.SetGeometry(shape)
    layer.CreateFeature(f)
    gdal.RasterizeLayer(raster, [1], layer, burn_values=[1])
    inside = raster.ReadAsArray().astype(bool)
    if not inside.any():
        raise ValueError("Draw a larger polygon with at least one half-metre cell.")
    return transform, inside


def _index(folder, bounds):
    path = folder / INDEX
    if not path.is_file():
        import requests
        try:
            with preparation_lock(folder/"catalogue"):
                if not path.is_file():
                    response = requests.get(CATALOGUE + "documentos/Informacion_Auxiliar_MDT50cm.zip",
                                            timeout=(8, 25), headers={"User-Agent": "Algarroba/1.0"})
                    response.raise_for_status()
                    tmp = path.with_suffix(".part")
                    tmp.write_bytes(response.content)
                    if not zipfile.is_zipfile(tmp):
                        return {}
                    tmp.replace(path)
        except (OSError, requests.RequestException):
            return {}
    try:
        table = next(n for n in zipfile.ZipFile(path).namelist() if n.endswith("_AND_25830.shp"))
        db = ogr.Open("/vsizip/"+path.as_posix()+"/"+table)
        layer = db.GetLayer()
        layer.SetSpatialFilterRect(*bounds)
        entries = {}
        for feature in layer:
            name = feature.GetField("FICHERO")
            if not TILE.fullmatch(name or ""):
                continue
            left, right, bottom, top = feature.GetGeometryRef().GetEnvelope()
            # A sheet touching only the outside edge has no pixels to contribute.
            if left < bounds[2] and top > bounds[1] and right > bounds[0] and bottom < bounds[3]:
                entries[name] = (str(feature.GetField("FECHA")), (left, bottom, right, top))
        return entries
    except (RuntimeError, StopIteration, zipfile.BadZipFile, AttributeError):
        return {}


def _native(path, bounds, expected=None):
    if path.is_symlink() or not path.is_file():
        return None
    try:
        ds = gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff"])
        if not ds or ds.RasterCount != 1 or not ds.GetSpatialRef() or not crs(25830).IsSame(ds.GetSpatialRef()):
            return None
        left, dx, a, top, b, dy = ds.GetGeoTransform()
        if (dx, a, b, dy) != (STEP, 0, 0, -STEP) or left%STEP or top%STEP:
            return None
        right, bottom = left+ds.RasterXSize*STEP, top-ds.RasterYSize*STEP
        if left >= bounds[2] or top <= bounds[1] or right <= bounds[0] or bottom >= bounds[3]:
            return None
        if expected and not np.allclose((left, bottom, right, top), expected, atol=.01, rtol=0):
            return None
        return ds
    except RuntimeError:
        return None


def _bounds(transform, size):
    h, w = size
    x, _, _, y, _, _ = transform
    return (x, y-h*STEP, x+w*STEP, y)


def validate(root, task):
    """Check a staged CNIG GeoTIFF against the official footprint and decode every block."""
    folder = root/BASE
    name, staging = task["sheet"], task["staging"]
    if not TILE.fullmatch(name) or not re.fullmatch(r"transfer-[a-zA-Z0-9_-]+", staging):
        raise ValueError("Invalid CNIG sheet or transfer.")
    path = folder/"sources"/staging/"sheet.part"
    if path.resolve().parent.parent != (folder/"sources").resolve() or path.is_symlink():
        raise ValueError("Invalid CNIG staging directory.")
    transform, inside = grid(task["geometry"])
    bounds = _bounds(transform, inside.shape)
    entry = _index(folder, bounds).get(name)
    if not entry:
        raise ValueError("This sheet is no longer in the selected CNIG region. Recheck files.")
    year, extent = entry
    ds = _native(path, bounds, extent)
    if not ds or ds.GetRasterBand(1).DataType != gdal.GDT_Float32:
        raise ValueError(f"{name} is not the expected native 0.5 m elevation sheet.")
    band = ds.GetRasterBand(1)
    valid = False
    for row in range(0, ds.RasterYSize, 512):
        if (folder/"cancel").exists():
            raise ValueError("Stopped by user.")
        block = band.ReadAsArray(0, row, ds.RasterXSize, min(512, ds.RasterYSize-row))
        if block is None:
            raise ValueError(f"The download of {name} is incomplete.")
        valid |= bool(np.any((block != band.GetNoDataValue()) & (block >= -100) & (block <= 4000)))
    if not valid:
        raise ValueError(f"No valid ground elevations found in {name}.")
    return dict(year=year, epsg=25830, metres=STEP, bounds=extent, version=name.split("-")[-1].split(".")[0])


def _roots(folder, root):
    roots = [folder/"sources", Path.home()/"Downloads", Path(root.anchor)/"Downloads"]
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as reg:
                roots.append(Path(os.path.expandvars(winreg.QueryValueEx(reg, "{374DE290-123F-4565-9164-39C4925E467B}")[0])))
        except OSError:
            pass
    return list(dict.fromkeys(roots))


def _sources(root, transform, size):
    folder = root/BASE
    folder.mkdir(exist_ok=True, parents=True)
    bounds = _bounds(transform, size)
    entries = _index(folder, bounds)
    names = {name: entry[0] for name, entry in entries.items()}
    files = {}
    for d in _roots(folder, root):
        for p in sorted(d.glob("MDT50CM-ETRS89-H30-*.tif")):
            if (not TILE.fullmatch(p.name) or p.name in files or (names and p.name not in names)
                    or p.is_symlink() or not p.is_file()):
                continue
            if _native(p, bounds, entries[p.name][1] if entries else None) is None:
                continue
            files[p.name] = p
    return files, names


def _load(transform, size, files, read):
    z = np.full(size, np.nan, np.float32)
    for path in files.values():
        ds = gdal.Open(str(path))
        left, _, _, top, _, _ = ds.GetGeoTransform()
        x, y = round((left-transform[0])/STEP), round((transform[3]-top)/STEP)
        col, row = max(0, -x), max(0, -y)
        x, y = max(x, 0), max(y, 0)
        w, h = min(ds.RasterXSize-col, size[1]-x), min(ds.RasterYSize-row, size[0]-y)
        band = ds.GetRasterBand(1)
        if read:
            block = band.ReadAsArray(col, row, w, h).astype(np.float32)
            block[block == band.GetNoDataValue()] = np.nan
            block[(block < -100) | (block > 4000)] = np.nan
        else:
            block = np.where(band.GetMaskBand().ReadAsArray(col, row, w, h), 0., np.nan)
        target = z[y:y+h, x:x+w]
        # Neighbouring survey sheets overlap. Use each cell once, without resampling.
        np.copyto(target, block, where=~np.isfinite(target), casting="unsafe")
    return z


def _plan(root, task, read):
    transform, inside = grid(task["geometry"])
    files, names = _sources(root, transform, inside.shape)
    z = _load(transform, inside.shape, files, read)
    valid = inside & np.isfinite(z)
    count = int(valid.sum())
    size = int(inside.sum())
    sources = [dict(name=name, year=names.get(name), bytes=p.stat().st_size,
                    modified=p.stat().st_mtime_ns) for name, p in files.items()]
    digest = [MODEL, task["region"], task["geometry"], sources, MARGIN]
    key = hashlib.sha256(json.dumps(digest, sort_keys=True).encode()).hexdigest()[:24]
    missing = sorted(set(names)-set(files))
    plan = dict(key=key, width=inside.shape[1], height=inside.shape[0], left=transform[0], top=transform[3],
                cells=size, covered=count, margin=MARGIN, missing=missing, sources=sources,
                marginCells=int(inside.size-size), marginCovered=int(np.isfinite(z).sum())-count,
                downloadBytes=len(missing)*SHEET_ESTIMATE,
                name=task["name"], region=task["region"], metres=STEP, model=MODEL, index=bool(names),
                maxBytes=int(inside.size*40+1000000), catalogue=CATALOGUE+"modelo-digital-terreno-mdt50cm")
    return plan, transform, inside, z


def plan(root, task):
    return _plan(root, task, False)[0]


def save(folder, name, data, transform, mask=None):
    raw = data.dtype == np.uint8
    ds = gdal.GetDriverByName("GTiff").Create(str(folder/(name+".tif")), data.shape[1], data.shape[0], 1,
        gdal.GDT_Byte if raw else gdal.GDT_Float32, options=["COMPRESS=DEFLATE", "TILED=YES", "PREDICTOR="+("2" if raw else "3")])
    ds.SetGeoTransform(transform)
    ds.SetProjection(crs(25830).ExportToWkt())
    ds.SetMetadataItem("TIFFTAG_COPYRIGHT", "Obra derivada de MDT50cm-cob3 2022-2025 CC-BY 4.0 scne.es")
    band = ds.GetRasterBand(1)
    band.SetDescription(name)
    band.SetNoDataValue(255 if raw else float("nan"))
    if mask is not None:
        data = np.where(mask, data, 255 if raw else np.nan)
    band.WriteArray(data)
    ds.FlushCache()
    ds = None


def build(root, task):
    from datetime import datetime, timezone
    base = root/BASE
    with preparation_lock(base/"compute"):
        def check():
            if (base/"cancel").exists():
                raise ValueError("Stopped by user.")
        def stage(step, label):
            check()
            write_record(base/"progress.json", dict(key=task.get("jobKey", task["key"]), step=step, label=label))
        stage(1, "Checking the saved boundary and native terrain")
        info, transform, inside, z = _plan(root, task, True)
        if info["key"] != task["key"] or not info["covered"] or info["covered"] != task["covered"]:
            raise ValueError("Terrain coverage changed. Check the region and its files again.")
        if task.get("jobKey") and (info["covered"] != info["cells"] or info["marginCovered"] != info["marginCells"]):
            raise ValueError("Gaps remain in the elevation data. Recheck files to use the available area.")
        if shutil.disk_usage(base).free < info["maxBytes"] + 1_000_000_000:
            raise ValueError("Free some storage for local terrain plus 1 GB of working space.")
        folder = base/info["key"]
        folder.mkdir(exist_ok=True)
        if (folder/"report.json").is_file():
            return {"key": info["key"]}
        x, _, _, y, _, _ = transform
        w, h = info["width"], info["height"]
        to_geo = osr.CoordinateTransformation(crs(25830), crs(4326))
        def geo(c, r):
            return list(to_geo.TransformPoint(x+c*STEP, y-r*STEP)[:2])
        info["corners"] = [geo(0, 0), geo(w, 0), geo(w, h), geo(0, h)]
        active = inside & np.isfinite(z)
        info["range"] = [float(z[active].min()), float(z[active].max())]
        stage(2, "Mapping relief, slope and curvature from unfilled terrain")
        save(folder, "height", z, transform)
        for name, data in terrain(z):
            check()
            save(folder, name, data, transform)
        stage(3, "Finding spill levels and routing flats to outlets")
        filled, flow, edge = route(z, check)
        stage(4, "Tracing upstream area and incomplete catchments")
        area, cut, dest, trunk = accumulate(flow, edge)
        info["truncated"] = int((active & cut).sum())
        info["channelCells"] = int((active & (area >= 100)).sum())
        stage(5, "Looking for faces across channels and linked steps")
        hits = screen(z, active, area, cut, dest, trunk, check)
        features = []
        for hit in hits:
            r, c = divmod(hit["i"], w)
            hit["point"] = geo(c+.5, r+.5)
            features.append(dict(type="Feature", geometry=dict(type="Point", coordinates=hit["point"]),
                                 properties={k: v for k, v in hit.items() if k not in ("point", "terms")} |
                                 dict(zip(TERMS, hit["terms"])) | {"interpretation": "Unverified terrain step"}))
        write_record(folder/"candidates.geojson", dict(type="FeatureCollection", features=features))
        stage(6, "Saving GeoTIFFs, coverage flags and the survey record")
        flags = inside.astype(np.uint8) + cut.astype(np.uint8)*2
        flags[~np.isfinite(z)] = 255
        for name, values in [("flags", flags), ("flow", flow), ("area", area), ("depth", filled-z)]:
            check()
            save(folder, name, values, transform, np.isfinite(z))
        check()
        info.update(created=datetime.now(timezone.utc).isoformat(), minArea=MIN_AREA,
                    weights=WEIGHTS, terms=TERMS, hits=hits, attribution="Obra derivada de MDT50cm-cob3 2022-2025 CC-BY 4.0 scne.es")
        write_record(folder/"report.json", info)
        return {"key": info["key"]}
