"""Rescue the partial Sentinel-2 observations unique to the former NDVI seed mosaics."""

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

from archive import checksum, read_record, write_record

DESTINATION = Path("sources/andarax/ndvi-recovered-2017")
EPOCH = date(2017, 1, 1)
NODATA = -9999.0


def _seeds(root):
    """Include checkpoints from previous outlines and unindexed earlier builds."""
    records = {}
    for stem in ("andarax.ndvi-filled", "andarax.ndvi-preview"):
        folder = root / "values" / stem
        archive = root / (stem + ".sqlite")
        if folder.resolve() != folder or archive.resolve() != archive:
            raise ValueError("Unexpected legacy seed location.")
        for path in folder.glob("ndvi-seed-*.tif"):
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Invalid seed file {path.name}.")
            records[path.relative_to(root).as_posix()] = {"checkpoints": [], "published": False}
        if not archive.exists():
            continue
        wal = archive.with_suffix(".sqlite-wal")
        if wal.exists() and wal.stat().st_size:
            raise ValueError(f"Close the viewer and checkpoint {archive.name} before retiring seeds.")
        with closing(sqlite3.connect(archive.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            manifest = json.loads(db.execute("SELECT payload FROM manifest WHERE id=1").fetchone()[0])
            entries = [(None, layer.get("gapFill", {}).get("seed")) for layer in manifest["layers"]]
            entries.extend((key, json.loads(data)) for key, data in
                           db.execute("SELECT key,result FROM progress WHERE job='ndvi-seed' ORDER BY key"))
        for key, seed in entries:
            if not seed:
                continue
            name = seed["values"]["path"]
            if name not in records or Path(name).parent != Path("values") / stem:
                raise ValueError(f"Missing seed for {archive.name}: {name}")
            record = records[name]
            if record.setdefault("seed", seed) != seed:
                raise ValueError(f"Conflicting source-day metadata for {name}.")
            if key is None:
                record["published"] = True
            else:
                record["checkpoints"].append(key)
    return records


def _describe(path):
    return {"path": path.name, "sha256": checksum(path), "bytes": path.stat().st_size}


def _export(path, seed, directory):
    """Only explicit supplemental days in the published mosaic are observations."""
    import numpy as np
    from osgeo import gdal

    with gdal.OpenEx(str(path), gdal.OF_RASTER, ["GTiff"]) as src:
        grid = seed["values"]
        if (src.RasterCount != 2 or src.GetRasterBand(2).GetDescription() != "Source day"
                or src.GetRasterBand(2).GetUnitType() != f"days since {EPOCH}"
                or [src.RasterYSize, src.RasterXSize] != grid["shape"]
                or list(src.GetGeoTransform()) != grid["transform"]
                or src.GetSpatialRef().GetAuthorityCode(None) != str(grid["crs"])):
            raise ValueError(f"Unexpected seed grid or date encoding in {path.name}.")
        values, days = src.ReadAsArray()
        valid = np.isfinite(values) & (values >= -1) & (values <= 1)
        if (np.count_nonzero(valid) != seed["filledPixels"] or np.any(valid != (days != NODATA))
                or np.any(valid & ((days < 0) | (days > 364) | (days != np.floor(days))))):
            raise ValueError(f"Invalid seed pixels in {path.name}.")
        extras = seed["extraDates"]
        if (sum(entry["pixels"] for entry in extras) != seed["filledPixels"] - seed["localPixels"]
                or len({entry["date"] for entry in extras}) != len(extras)):
            raise ValueError(f"Inconsistent supplemental dates in {path.name}.")
        for entry in sorted(extras, key=lambda x: x["date"]):
            day = date.fromisoformat(entry["date"])
            mask = valid & (days == (day - EPOCH).days)
            if not entry["sourceIds"] or not entry["pixels"] or np.count_nonzero(mask) != entry["pixels"]:
                raise ValueError(f"Incorrect source-day count for {day}.")
            target = directory / f"{day}-partial.tif"
            data = np.where(mask, values, np.float32(NODATA))
            with gdal.GetDriverByName("GTiff").Create(
                    str(target), src.RasterXSize, src.RasterYSize, 1, gdal.GDT_Float32,
                    options=["TILED=YES", "COMPRESS=ZSTD", "PREDICTOR=3"]) as dst:
                dst.SetGeoTransform(src.GetGeoTransform())
                dst.SetProjection(src.GetProjection())
                dst.SetMetadata({"OBSERVATION_DATE": str(day), "PARTIAL": "YES", "SEED": path.name,
                                 "SOURCE_IDS": json.dumps(entry["sourceIds"])})
                band = dst.GetRasterBand(1)
                band.SetNoDataValue(NODATA)
                band.SetDescription("Partial clear Sentinel-2 NDVI")
                band.WriteArray(data)
            with gdal.Open(str(target)) as test:
                if not np.array_equal(test.ReadAsArray(), data):
                    raise ValueError(f"Cannot verify recovered pixels for {day}.")
            yield {**entry, **_describe(target), "partial": True, "backup": path.name}


def _report(root, index):
    total = 0
    for item in index["backups"] + index["observations"]:
        path = root / DESTINATION / item["path"]
        if (path.parent != root / DESTINATION or path.is_symlink() or not path.is_file()
                or _describe(path) != {key: item[key] for key in ("path", "sha256", "bytes")}):
            raise ValueError(f"Cannot verify saved seed file {path.name}.")
        total += item["bytes"]
    return {"manifest": (DESTINATION / "manifest.json").as_posix() if index["backups"] else None,
            "backups": len(index["backups"]), "dates": [x["date"] for x in index["observations"]],
            "pixels": sum(x["pixels"] for x in index["observations"]), "bytes": total}


def preserve_seeds(root):
    """Call with legacy preparation locks held, before removing any input."""
    root = Path(root).resolve()
    folder = root / DESTINATION
    if folder.resolve() != folder:
        raise ValueError("Unexpected seed backup location.")
    manifest = folder / "manifest.json"
    records = _seeds(root)
    previous = read_record(manifest)
    if previous:
        by_name = {item["original"]: item for item in previous["backups"]}
        for name, metadata in records.items():
            item = by_name.get(name)
            if not item or item["sha256"] != checksum(root / name) or item.get("seed") != metadata.get("seed"):
                raise ValueError(f"Seed changed after preservation: {name}.")
        return _report(root, previous)

    index = {"version": 1, "backups": [], "observations": []}
    if not records:
        return _report(root, index)
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as temp:
        staging = Path(temp)
        for name, metadata in sorted(records.items()):
            source = root / name
            copy = staging / source.name
            if copy.exists():
                raise ValueError(f"Ambiguous seed filename {source.name}.")
            shutil.copyfile(source, copy)
            info = _describe(copy)
            if info["sha256"] != checksum(source):
                raise ValueError(f"Cannot verify backup of {source.name}.")
            index["backups"].append({"original": name, **metadata, **info})
            if metadata["published"] and metadata["seed"]["extraDates"]:
                index["observations"].extend(_export(copy, metadata["seed"], staging))
        for file in staging.iterdir():
            file.replace(folder / file.name)
    report = _report(root, index)
    write_record(manifest, index)
    if read_record(manifest) != index:
        raise ValueError("Seed recovery manifest verification failed.")
    return report
