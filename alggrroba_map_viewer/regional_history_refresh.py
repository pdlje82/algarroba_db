"""Independent 30 m tree-source refresh. Never publish scores or fetch Copernicus tiles."""
from pathlib import Path
import re
from time import monotonic

from archive import read_record
import historical_tree_sources as sources

JOB = "historyInputs"
_WORKING = 500_000_000
# One 30 m Float32 map across the approved mainland plus compression overhead.
_MAP = 100_000_000
_STAGED = Path("sources/andarax/eco-structure/copernicus")


def _present(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except FileNotFoundError:
        return False


def _epoch_files(folder, year):
    stem = f"gfcc-{year}"
    try:
        meta = read_record(folder / (stem + ".json"))
        dates = meta.get("datedYears")
        if (not isinstance(dates, list) or not all(type(y) is int and 2000 <= y <= 2099 for y in dates)
                or (year == 2010 and not dates) or not meta.get("coverage")):
            return []
        return [folder / (stem + ".tif"), *(folder / f"gfcc-dated-{y}.tif" for y in dates)]
    except (OSError, ValueError):
        return []


def preview(root):
    """Estimate missing crops without GIS imports, credentials or provider requests."""
    from regional_jobs import space
    folder = root / sources.FOLDER
    csic = read_record(folder / "csic.json")
    saved = sum(_present(path) for path in folder.glob("csic-*-????.tif"))
    # Initial inventory covers 2008–2023 except 2012–13, two variables per year.
    # A live catalogue check may discover later releases.
    missing = max(0, max(28, csic.get("total", 0)) - saved)
    gpw = sum(not _present(folder / f"gpw-{y}.tif") for y in sources.GPW_YEARS)
    glad = sum(not _present(folder / f"glad-{y}.tif") for y in sources.GLAD_YEARS)
    nasa = sum(not files or not all(map(_present, files)) for files in
               (_epoch_files(folder, y) for y in sources.GFCC_YEARS))
    tiles = sum(path.is_file() for path in (root / _STAGED).rglob("*.tif*"))
    retained = (missing + gpw + glad + 4 * nasa + tiles) * _MAP
    budget = space(root, retained + _WORKING)
    plan = dict(steps=[
        f"Check the CSIC forest catalogue for new cover and height maps. {saved} local maps found.",
        f"Fetch missing annual heights. {glad} GLAD and {gpw} Global Pasture Watch years needed.",
        f"Check NASA tree cover for 2010 and 2015. {nasa} reference periods need Earthdata.",
        "Import any local Copernicus tree-cover tiles. No Copernicus download or score calculation.",
        "Estimates use known releases. New CSIC maps can increase the transfer."],
        downloadBytes=1_000_000 + (missing + gpw + glad) * _MAP + nasa * 600_000_000,
        retainedBytes=retained, workingBytes=_WORKING, usedBytes=budget["used"], limitBytes=budget["limit"])
    if not (root / "regional/municipalities.geojson").is_file():
        plan["blocked"] = "Prepare the regional municipality boundaries first."
    elif budget["blocked"]:
        plan["blocked"] = budget["blocked"]
    return plan


def _verify_files(root, kind, bounds):
    """Check original cropped pixels, not just the provider's final progress message."""
    import numpy as np
    from osgeo import gdal
    from geodata import ANALYSIS_CRS, NODATA

    folder = root / sources.FOLDER
    if kind == "csic":
        record = read_record(folder / "csic.json")
        paths = [folder / name for name in record.get("inputs", {})
                 if re.fullmatch(r"csic-(canopy|height)-20\d\d\.tif", name)]
        if (not paths or record.get("state") != "complete"
                or record.get("done") != record.get("total") or len(paths) < record["total"]):
            return False
    elif kind == "gfcc":
        paths = []
        for year in sources.GFCC_YEARS:
            files = _epoch_files(folder, year)
            if not files:
                return False
            paths.extend(files)
    elif kind == "clms":
        paths = list(folder.glob("clms-????.tif"))
    else:
        years = sources.GLAD_YEARS if kind == "glad" else sources.GPW_YEARS
        paths = [folder / f"{kind}-{year}.tif" for year in years]
    west, south, east, north = bounds
    for path in paths:
        if not _present(path):
            return False
        with gdal.OpenEx(str(path), allowed_drivers=["GTiff"]) as ds:
            if (ds.RasterCount != 1 or ds.GetGeoTransform() != (west, 30, 0, north, 0, -30)
                    or ds.RasterXSize * 30 != east-west or ds.RasterYSize * 30 != north-south
                    or not ds.GetSpatialRef() or ds.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)):
                return False
            values = ds.ReadAsArray()
            valid = (values >= 0) & (values <= 100.001)
            if not valid.any() or not np.all(valid | (values == NODATA)):
                return False
    return True


class _StorageStop(ValueError):
    pass


def run(root, progress):
    from osgeo import gdal
    import historical_tree_epochs as epochs
    from regional_jobs import space
    from regional_tree_mask import footprint

    plan = preview(root)
    if plan.get("blocked"):
        raise ValueError(plan["blocked"])
    gdal.UseExceptions()
    bounds, _ = footprint(root)
    checks = [
        ("csic", "CSIC forest cover and height", sources.download),
        ("glad", "GLAD tree height", epochs.glad),
        ("gpw", "Global Pasture Watch height", sources.median_height),
        ("gfcc", "NASA tree cover", epochs.nasa),
        ("clms", "Local Copernicus tree cover", epochs.copernicus),
    ]
    total, issues = len(checks), []
    last_check = monotonic()
    for done, (kind, title, action) in enumerate(checks):
        def report(detail="", **_):
            nonlocal last_check
            if monotonic() - last_check > 30:
                budget = space(root, _WORKING)
                if budget["blocked"]:
                    raise _StorageStop(budget["blocked"])
                last_check = monotonic()
            # Provider messages can contain signed locations or absolute paths.
            year = re.fullmatch(r"(?:GFCC30TC_p\d{3}r\d{3}_TC_)?(20\d\d)", str(detail))
            progress(stage=title, done=done, total=total, historyIssues=list(issues),
                     detail=f"Checking {year[1]}" if year else "Checking saved maps and missing inputs")

        report()
        try:
            action(root, report)
            if not _verify_files(root, kind, bounds):
                issues.append(f"{title} · Some saved maps are incomplete or do not match the regional grid.")
        except _StorageStop:
            raise
        except Exception:
            hint = "Check your Earthdata token and connection." if kind == "gfcc" else (
                "Check the staged GeoTIFFs." if kind == "clms" else "Check your connection and retry.")
            issues.append(f"{title} · Could not finish the check. {hint}")
    return dict(state="partial" if issues else "complete", jobs=[JOB], done=total, total=total,
                stage="Some historical inputs need review" if issues else "Historical inputs checked",
                detail="Saved maps remain available. Recalculate historical tree evidence to use new inputs.",
                historyIssues=issues)
