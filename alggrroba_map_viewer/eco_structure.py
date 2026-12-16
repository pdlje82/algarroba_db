"""Publish regional crown cover and dated vegetation-height evidence for chosen areas."""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import md5, sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import urlparse
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr

from alhama import layer
from archive import ArchiveWriter, data_directory, preparation_lock, profile_directory, read_manifest, read_record
from eco_structure_crops import FOLDER, TREE_IDS, su_coverage
from eco_structure_survey import first_height, grid_and_mask, load_sample, second_height, study_mask
from geodata import ANALYSIS_CRS, NODATA, keep_values, make_raster, pack_raster, ramp_legend
from import_products import GROUP_VEGETATION
from ndvi_observations import signature
from regional import fetch
from regional_vectors import LAND_COVER, download_land_cover

ARCHIVE = "andarax.eco-structure.sqlite"
METHOD = "andarax-structure-v1"
STAC = "https://stac.dataspace.copernicus.eu/v1/collections/clms_vlcc_tree-cover-density_europe_10m_yearly_v1/items"
CLMS = "https://land.copernicus.eu/en/products/high-resolution-layer-forests-and-tree-cover?tab=tree_cover_density"
SU = "https://doi.org/10.1038/s41597-025-05021-9"
IGN = "https://pnoa.ign.es/pnoa-lidar/modelo-digital-de-superficie-normalizado"
COVER = [(0, "#dbbf8f"), (10, "#e5dd9c"), (25, "#c2d984"), (45, "#69b16e"),
         (65, "#298562"), (85, "#126651"), (100, "#073938")]
HEIGHT = [(0, "#f5dfa4"), (1, "#e7d880"), (3, "#a9c674"), (5, "#4bad77"),
          (10, "#198279"), (15, "#1c5986"), (25, "#312858")]
ORCHARDS = [(0, "#515d62"), (1, "#e7ad45")]
TCD_FILENAME = re.compile(r"CLMS_HRLVLCC_TCD_S(20\d\d)_R10m_(E\d\dN\d\d)_03035_V01_R\d\d\.tif")


def _tcd_files(directory):
    directory = directory.resolve()
    files = defaultdict(dict)
    for path in sorted(directory.glob("*.tif")):
        if (match := TCD_FILENAME.fullmatch(path.name)) and path.resolve() == path:
            year, tile = match.groups()
            if tile in ("E31N16", "E32N16"):
                files[int(year)][tile] = path
    return {year: list(tiles.values()) for year, tiles in files.items() if len(tiles) == 2}


def _download_tcd(root, base, progress, cached_only=False, *, historical=False):
    """Use only the official CDSE HTTPS alternate. Credentials stay outside the archive."""
    directory = root / FOLDER / "copernicus"
    if historical:
        # A historical import must not switch the detailed model's preferred source.
        directory = directory / "history"
    directory.mkdir(exist_ok=True, parents=True)
    if cached_only:
        return _tcd_files(directory)
    token_path = profile_directory().parent / "copernicus-token.txt"
    token = (os.environ.get("CDSE_ACCESS_TOKEN") or
             (token_path.read_text(encoding="utf-8-sig") if token_path.is_file() else "")).strip()
    if not token:
        if historical:
            raise ValueError(f"Copernicus access requires a current token in {token_path}.")
        return _tcd_files(directory)
    if not re.fullmatch(r"[a-zA-Z0-9._~+/=-]+", token):
        raise ValueError("Supply the raw Copernicus access token on one line.")
    content = json.loads(fetch(STAC, {"bbox": ",".join(map(str, base["bounds"])), "limit": 100}))
    items = content["features"]
    if historical:
        items = [r for r in items if (match := TCD_FILENAME.fullmatch(r["id"] + ".tif"))
                 and match[2] in ("E31N16", "E32N16")]
        if not items:
            raise ValueError("No matching Copernicus tree-cover tiles are currently available.")
    for i, record in enumerate(items, 1):
        name = record["id"] + ".tif"
        match = TCD_FILENAME.fullmatch(name)
        if not match or match[2] not in ("E31N16", "E32N16"):
            continue
        target = directory / name
        if historical and (directory.parent / name).is_file():
            continue
        asset = record["assets"]["data"]
        link = asset["alternate"]["https"]["href"]
        parsed = urlparse(link)
        if (parsed.scheme != "https" or parsed.netloc != "download.dataspace.copernicus.eu"
                or not parsed.path.startswith("/odata/v1/Products(")):
            raise ValueError("Unexpected Copernicus data host.")
        if not target.is_file():
            from urllib.request import build_opener, HTTPRedirectHandler, Request

            class NoRedirect(HTTPRedirectHandler):
                def redirect_request(self, *args):
                    return None

            req = Request(link, headers={"Authorization": "Bearer " + token})
            try:
                with build_opener(NoRedirect).open(req, timeout=100) as response:
                    raw = response.read(150_000_001)
            except (OSError, ValueError):
                raise ValueError("Copernicus could not supply a cover tile. Check your CDSE access token.") from None
            if len(raw) != asset["file:size"] or len(raw) > 150_000_000 or raw[:2] not in (b"II", b"MM"):
                raise ValueError("Incomplete Copernicus tree-cover tile.")
            # STAC file:checksum uses the Multihash MD5 identifier d501 and 16-byte digest.
            checksum = asset.get("file:checksum", "")
            if checksum.startswith("d50110") and md5(raw, usedforsecurity=False).hexdigest() != checksum[6:]:
                raise ValueError("The Copernicus tile did not match its catalog checksum.")
            temp = directory / (uuid4().hex + ".tmp")
            try:
                temp.write_bytes(raw)
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
        progress(stage="Copernicus tree cover", done=i, total=len(items), detail=name)
    return _tcd_files(directory)


def _tcd(paths, grid):
    for path in paths:
        tile = TCD_FILENAME.fullmatch(path.name)[2]
        west, north = int(tile[1:3]) * 100000, (int(tile[4:]) + 1) * 100000
        with gdal.Open(str(path)) as src:
            if (src.RasterCount != 1 or src.GetSpatialRef().GetAuthorityCode(None) != "3035"
                    or (src.RasterXSize, src.RasterYSize) != (10000, 10000)
                    or src.GetGeoTransform() != (west, 10, 0, north, 0, -10)):
                raise ValueError("Expected 10 m Copernicus tree cover on the European equal-area grid.")
    with gdal.Warp("", [str(path) for path in paths], format="MEM", dstSRS="EPSG:25830",
                   outputBounds=grid["bounds"], width=grid["width"], height=grid["height"],
                   resampleAlg="near", dstNodata=NODATA, outputType=gdal.GDT_Float32) as src:
        data = src.ReadAsArray()
    data[(data < 0) | (data > 100)] = NODATA
    return data


def _orchards(root, grid):
    """Tag only explicit olive, citrus and fruit classes. Woody mosaics are ambiguous."""
    directory = root / "sources/reference/rediam-land-cover"
    index = read_record(directory / "subsets.json")
    paths = [directory / name for name in index.get("parts", [])]
    # The existing AL20 survey extends farther west, north and south than the
    # present study region. Only its eastern extension needs to be downloaded.
    old = index.get("bounds", [])
    west, south, east, north = grid["bounds"]
    if (paths and len(old) == 4 and old[0] <= west < old[2] and old[1] <= south and old[3] >= north
            and all(p.is_file() and p.resolve().parent == directory for p in paths)):
        if east > old[2]:
            strip = (old[2], south, east, north)
            paths.extend(download_land_cover(root, strip, area="andarax-context-east"))
    else:
        paths = download_land_cover(root, grid["bounds"], area="andarax")
    if any(p.resolve().parent != directory or p.suffix != ".gpkg" for p in paths):
        raise ValueError("Unexpected REDIAM survey location.")
    image = make_raster(grid["bounds"], np.full(grid["mask"].shape, NODATA, np.float32))
    for path in paths:
        with ogr.Open(str(path)) as ds:
            source = ds.GetLayer()
            if (source.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)
                    or source.FindFieldIndex("DES_UC07", True) < 0):
                raise ValueError("Unsupported REDIAM land-cover survey.")
            source.SetSpatialFilterRect(*grid["bounds"])
            source.SetAttributeFilter("DES_UC07 IS NOT NULL AND DES_UC07 <> '0'")
            gdal.RasterizeLayer(image, [1], source, burn_values=[0])
            source.SetAttributeFilter("DES_UC07 LIKE '%: OLIVAR' OR DES_UC07 LIKE '%: OLIVOS' OR "
                                      "DES_UC07 LIKE '%: CITRICOS' OR DES_UC07 LIKE '%: FRUTALES%'")
            gdal.RasterizeLayer(image, [1], source, burn_values=[1])
    return image.ReadAsArray()


def _frame(writer, base, grid, key, values, year, title, unit, palette, source, survey, date=None, period=None):
    data = np.where(grid["mask"] & np.isfinite(values), values, NODATA).astype(np.float32)
    count = int((data != NODATA).sum())
    if not count:
        raise ValueError(f"No valid samples for {title} ({year}).")
    digest = sha256((METHOD + source + survey).encode())
    digest.update(data.tobytes())
    asset = f"eco-{key}-{year}-{digest.hexdigest()[:16]}"
    ds = make_raster(grid["bounds"], data, names=[title], units=[unit])
    ds.SetMetadata({"SOURCE": source, "SURVEY": survey, "METHOD": METHOD})
    start, end = period or (f"{year}-01-01", f"{year}-12-31")
    info = {"captured": date or f"{year}-07-01", "interval": "year", "year": year,
            "periodStart": start, "periodEnd": end,
            "label": survey, "survey": survey, "dataSource": source,
            "coverage": round(100 * count / grid["mask"].sum(), 2)}
    saved = writer.asset(asset)
    if saved and not (writer.target.parent / saved["values"]["path"]).is_file():
        repaired = keep_values(writer.target, asset, ds)
        if repaired["path"] != saved["values"]["path"]:
            raise ValueError("Unable to recreate the missing survey file.")
    frame = pack_raster(writer, asset, ds, info, base["bounds"], 14, palette=palette)
    return {**frame, **info}


def _canopy(root, base, grid, writer, progress, cached_only):
    paths = _download_tcd(root, base, progress, cached_only=cached_only)
    frames = []
    if paths:
        title = "Tree canopy cover"
        source = "Copernicus Land Monitoring Service · Tree Cover Density"
        url = CLMS
        note = ("Modelled percentage of ground covered by tree crowns. Native 10 m data reprojected by nearest "
                "neighbour. Annual estimates can smooth short-term changes. Agricultural trees are included.")
        for year in sorted(paths):
            data = _tcd(paths[year], grid)
            frames.append(_frame(writer, base, grid, "canopy", data, year, title, "%", COVER, source, str(year)))
    else:
        title, url = "Tree cover estimate", SU
        source = "Su et al. (2025) · GEDI and Sentinel · Iberian tree coverage ratio"
        note = ("Annual crown cover modelled at 10 m from Sentinel-1 radar and Sentinel-2 optical imagery. "
                "Su et al. trained a U-Net model on GEDI laser observations. Values clipped to 0–100%. "
                "Low cover, orchards and scrub can be confused. The model shares inputs with greenness. "
                "Compare with aerial photos. For Copernicus Tree Cover Density, save a Copernicus Data Space "
                "access token in %LOCALAPPDATA%/Algarroba/copernicus-token.txt and update structure.")
        for year in sorted(TREE_IDS):
            if cached_only and not list((root / FOLDER / "su").glob(f"{year}-*/cover.tif")):
                continue
            path = su_coverage(root, grid, year, progress)
            progress(stage="Rendering tree cover", done=len(frames), total=len(TREE_IDS), detail=str(year))
            with gdal.Open(str(path)) as src:
                data = src.ReadAsArray()
            frames.append(_frame(writer, base, grid, "canopy", data, year, title, "%", COVER,
                                 f"{source} · doi:10.5281/zenodo.{TREE_IDS[year]}", str(year)))
    if not frames:
        return None
    return layer("eco-canopy", title, GROUP_VEGETATION, "event", frames, source, url,
                 note=note + " The midyear marker represents a full year. Avoid using the fire year as a baseline.",
                 resolution=10, unit="%", legend=ramp_legend(COVER, "%"))


def build_structure(root, progress, *, areas=None, cached_only=False):
    """Publish a complete set atomically and retain prior selections on future updates."""
    root = Path(root).resolve()
    target = root / ARCHIVE
    with preparation_lock(target):
        base = read_manifest(root / "andarax.sqlite")
        previous = read_manifest(target) if target.is_file() else {}
        grid = grid_and_mask(base)
        chosen = {}
        for feature in list(previous.get("areas", [])) + list(areas or []):
            chosen[signature(feature)] = feature
        mask = study_mask(root, grid, chosen.values())
        layers = []
        with ArchiveWriter(target, append=target.is_file(), resume=True) as writer:
            canopy = _canopy(root, base, grid, writer, progress, cached_only)
            if canopy:
                layers.append(canopy)
            if mask.any():
                heights = []
                for reader, year, survey, provider, day, period in (
                    (first_height, 2014, "Dec 2014 – Jan 2015", "IGN PNOA-LiDAR MDSnV · CC BY 4.0",
                     "2014-12-31", ("2014-12-01", "2015-01-31")),
                    (second_height, 2020, "Jul – Oct 2020", "Guerra-Hernandez et al. (2024) · PNOA-LiDAR · "
                     "doi:10.5281/zenodo.13946862", "2020-07-01", ("2020-07-01", "2020-10-31")),
                ):
                    data = reader(root, grid, mask, progress)
                    heights.append(_frame(writer, base, grid, "height", data, year, "Vegetation height", "m",
                                          HEIGHT, provider, survey, day, period))
                layers.append(layer("eco-height", "Vegetation height", GROUP_VEGETATION, "event", heights,
                                    "IGN PNOA laser surveys · first and second coverage", IGN,
                                    resolution=10, unit="m", legend=ramp_legend(HEIGHT, "m"),
                                    note="Selected areas plus a 2 km buffer around pilot fires. First survey uses peak positive "
                                    "2.5 m vegetation returns in each 10 m cell. Zeros are ambiguous and withheld. "
                                    "Isolated tall returns can be artifacts. "
                                    "Guerra-Hernandez et al. (2024, doi:10.5281/zenodo.13946862) derived the 2020 "
                                    "10 m surface with a pit-free canopy algorithm. Acquisition density and "
                                    "methods differ. Check coverage before interpreting change as growth."))
            progress(stage="Reading the 2007 REDIAM land survey", done=0, total=1)
            context = _frame(writer, base, grid, "orchards", _orchards(root, grid), 2007, "Orchard context",
                             "class", ORCHARDS, "REDIAM MUCVA25", "2007 survey")
            layers.append(layer("eco-orchards", "Orchard context · 2007", GROUP_VEGETATION, "static", [context],
                                "REDIAM · MUCVA25 land cover", LAND_COVER, resolution=10, unit="class",
                                note="Orange shows 2007 land-use polygons explicitly classified as olive, citrus "
                                "or fruit cultivation. Grey includes ambiguous woody crop classes. Current land "
                                "use can differ. This is context only and has no influence on the tree score.",
                                legend=[{"text": text, "color": color} for text, (_, color) in
                                        zip(("Other surveyed land", "Orchards"), ORCHARDS)]))
            assets = [f["asset"] for item in layers for f in item["frames"]]
            revision = signature([METHOD, base["boundary"], assets])
            dates = [f["captured"] for item in layers for f in item["frames"]]
            manifest = dict(boundary=base["boundary"], bounds=base["bounds"], base=layers[0]["id"],
                            revision=revision, method=METHOD, title="Andarax tree cover and height",
                            start=min(dates), end=max(dates), coverage=[], layers=layers, areas=list(chosen.values()),
                            preparedAt=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            writer.publish(manifest)
        progress(stage="Vegetation structure ready", done=1, total=1)
        return manifest


if __name__ == "__main__":
    build_structure(data_directory(), lambda **kw: print(*kw.values(), flush=True))
