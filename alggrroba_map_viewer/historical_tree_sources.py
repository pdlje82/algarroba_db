"""Download only the applicable 30 m windows of the CSIC Andalucía forest maps.

The catalogue currently omits 2012 and 2013. Never substitute adjacent years.
Run with QGIS Python. Saved crops are independent of both tree score archives.
"""
import json
from pathlib import Path
import re
import time
from urllib.request import urlopen

from archive import data_directory, preparation_lock, read_record, write_record

FOLDER = Path("regional/structure/historical")
HOST = "https://bosques.csic.es"
GPW_YEARS = range(2008, 2023)
GLAD_YEARS = tuple(range(2008, 2022))
GFCC_YEARS = (2010, 2015)
CATALOG = HOST + "/inventario/catalogo.json"
KEYS = {"FCC": ("canopy", "%", 100), "H": ("height", "m", 100)}


def products(catalog):
    for item in catalog["capas"]:
        year, variable = item["anyo"], item["variable"]
        if (item["producto"] != "sat" or item["region"] != "61" or variable not in KEYS
                or type(year) is not int or year < 2008):
            continue
        band = item["bandas"][0]
        if (not re.fullmatch(rf"ForVar_Sat/CCAA_61_{variable}_[A-Za-z0-9]+_{year}\.cog", item["fichero"])
                or item["crs"] != "EPSG:32630" or item["res_m"] != 30 or band["nombre"] != variable
                or band["n"] != 1 or not 0 < band["escala"] <= 1):
            raise ValueError(f"Check the CSIC grid or units for {variable} in {year}.")
        yield item


def decode(raw, mask, item):
    import numpy as np
    from geodata import NODATA
    band = item["bandas"][0]
    values = raw.astype(np.float32) * band["escala"] + band["offset"]
    valid = (mask & (raw != item["nodata"]) & np.isfinite(values)
             & (values >= 0) & (values <= KEYS[item["variable"]][2]))
    if not valid.any():
        raise ValueError("The CSIC source contains no usable data for this area.")
    return np.where(valid, values, NODATA).astype(np.float32)


def crop(path, bounds, mask, item):
    from osgeo import gdal
    from eco_structure_crops import save_tif
    from geodata import ANALYSIS_CRS, crs, NODATA
    key, unit, _ = KEYS[item["variable"]]
    with gdal.Open("/vsicurl/" + HOST + "/datos/" + item["fichero"]) as src:
        band = src.GetRasterBand(1)
        if (band.GetNoDataValue() != item["nodata"] or not src.GetSpatialRef().IsSame(crs(32630))
                or src.GetGeoTransform()[1:3] != (30, 0) or src.GetGeoTransform()[5] != -30):
            raise ValueError("The forest map no longer matches the CSIC catalogue.")
        with gdal.Warp("", src, format="MEM", srcBands=[1], outputBounds=bounds, width=mask.shape[1],
                       height=mask.shape[0], dstSRS=f"EPSG:{ANALYSIS_CRS}", resampleAlg="near",
                       dstNodata=item["nodata"], errorThreshold=0) as aligned:
            values = decode(aligned.ReadAsArray(), mask, item)
    save_tif(path, bounds, values, f"CSIC {item['anyo']} · {key}", unit)
    return int((values != NODATA).sum())


def median_height(root, progress=None):
    """Crop GPW's 30 m median vegetation height, never the 90 m Zenodo overview.

    Source inventory https://zenodo.org/records/15198700/files/gsvh-30m.csv
    The processor uses this only where neither tree-specific input exists.
    """
    import numpy as np
    from osgeo import gdal
    from eco_structure_crops import save_tif
    from geodata import ANALYSIS_CRS, NODATA, cutline_mask
    from regional_tree_mask import footprint
    gdal.UseExceptions()
    folder = root / FOLDER
    folder.mkdir(exist_ok=True, parents=True)
    with preparation_lock(folder / "gpw"), gdal.config_options({
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_TIMEOUT": "45",
        "GDAL_HTTP_CONNECTTIMEOUT": "12", "GDAL_HTTP_MAX_RETRY": "2",
        "GDAL_HTTP_RETRY_DELAY": "5", "GDAL_PAM_ENABLED": "NO"
    }):
        bounds, shape = footprint(root)
        w, s, e, n = bounds
        mask = cutline_mask(shape, bounds, (e-w)//30, (n-s)//30)
        saved = read_record(folder / "gpw.json")
        for year in GPW_YEARS:
            path = folder / f"gpw-{year}.tif"
            url = ("https://s3.opengeohub.org/gpw/arco/gpw_short.veg.height_egbt_m_30m_s_"
                   f"{year}0101_{year}1231_go_epsg.4326_v1.tif")
            if not path.is_file():
                if progress:
                    progress(detail=str(year))
                print("Reading median vegetation height", year, flush=True)
                with gdal.Open("/vsicurl/" + url) as src:
                    band = src.GetRasterBand(1)
                    if (band.GetScale() != .1 or band.GetOffset() != 0 or band.GetNoDataValue() != -32000
                            or src.GetSpatialRef().GetAuthorityCode(None) != "4326"
                            or abs(src.GetGeoTransform()[1] - .00025) > 1e-10):
                        raise ValueError(f"Check GPW's 30 m grid and scale for {year}.")
                    with gdal.Warp("", src, format="MEM", outputBounds=bounds, width=mask.shape[1],
                                   height=mask.shape[0], dstSRS=f"EPSG:{ANALYSIS_CRS}",
                                   dstNodata=-32000, resampleAlg="near", errorThreshold=0) as aligned:
                        raw = aligned.ReadAsArray()
                valid = mask & (raw >= 0) & (raw <= 200)
                if valid.sum() < mask.sum() * .95:
                    raise ValueError(f"Unexpected gaps in the GPW height map for {year}.")
                values = np.where(valid, raw.astype(np.float32) * .1, NODATA)
                save_tif(path, bounds, values, f"GPW {year} median vegetation height", "m")
            if saved.get(path.name) != url:
                saved[path.name] = url
                write_record(folder / "gpw.json", saved)
        print("Saved", len(saved), "annual GPW height maps", flush=True)


def download(root, progress=None):
    from osgeo import gdal
    from geodata import cutline_mask
    from regional_tree_mask import footprint
    gdal.UseExceptions()
    folder = root / FOLDER
    folder.mkdir(exist_ok=True, parents=True)
    with preparation_lock(folder / "csic"), gdal.config_options({
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_TIMEOUT": "45",
        "GDAL_HTTP_CONNECTTIMEOUT": "12", "GDAL_HTTP_MAX_RETRY": "2",
        "GDAL_HTTP_RETRY_DELAY": "5", "GDAL_PAM_ENABLED": "NO"
    }):
        bounds, shape = footprint(root)
        w, s, e, n = bounds
        mask = cutline_mask(shape, bounds, (e-w)//30, (n-s)//30)
        # A failed catalogue check must never replace a good local inventory.
        previous = read_record(folder / "csic.json")
        with urlopen(CATALOG, timeout=40) as response:
            jobs = list(products(json.load(response)))
        if not jobs:
            raise ValueError("No matching Andalucía forest maps in the CSIC catalogue.")
        jobs.sort(key=lambda i: (i["anyo"], i["variable"]))
        saved, errors = {}, {}
        def report(state, detail):
            write_record(folder / "csic.json", dict(state=state, done=len(saved), total=len(jobs),
                         detail=detail, inputs={**previous.get("inputs", {}), **saved}, errors=errors, source=CATALOG))
            print(state, len(saved), "/", len(jobs), detail, flush=True)
        try:
            for item in jobs:
                key = KEYS[item["variable"]][0]
                name = f"csic-{key}-{item['anyo']}.tif"
                path = folder / name
                record = dict(url=HOST + "/datos/" + item["fichero"], band=item["bandas"][0])
                if path.is_file():
                    saved[name] = previous.get("inputs", {}).get(name, record)
                    continue
                if progress:
                    progress(detail=str(item["anyo"]))
                for attempt in range(3):
                    report("running", f"CSIC Andalucía · {key} {item['anyo']}")
                    try:
                        record["valid"] = crop(path, bounds, mask, item)
                        saved[name] = record
                        break
                    except (OSError, RuntimeError, ValueError) as exc:
                        gdal.VSICurlClearCache()
                        if attempt == 2:
                            errors[name] = type(exc).__name__
                        else:
                            report("retrying", f"Retrying CSIC {key} {item['anyo']}.")
                            time.sleep(3 * (attempt+1))
        except Exception:
            report("failed", "CSIC forest map preparation stopped. Retry to reuse saved crops.")
            raise
        if errors:
            report("failed", f"{len(errors)} CSIC maps need a retry. Rerun to reuse saved crops.")
            raise RuntimeError("Missing CSIC maps.")
        report("complete", "CSIC annual forest cover and height saved")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--source", choices=("csic", "gpw", "both"), default="both")
    args = parser.parse_args()
    if args.source != "gpw":
        download(args.data_dir)
    if args.source != "csic":
        median_height(args.data_dir)
