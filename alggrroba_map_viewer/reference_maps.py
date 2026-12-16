"""Prepare regional terrain and aerial reference maps from IGN services."""

from io import BytesIO

import numpy as np
from osgeo import gdal
from PIL import Image

from alhama import GROUP_TERRAIN, GROUP_VEGETATION, frame, layer
from geodata import ASPECT, DEM, NODATA, SLOPE, cutline_mask, make_raster, normalized_bounds, pack_raster, ramp_legend

ELEVATION = "https://servicios.idee.es/wcs-inspire/mdt"
PNOA_CURRENT = "https://www.ign.es/wms-inspire/pnoa-ma"
PNOA_HISTORIC = "https://www.ign.es/wms/pnoa-historico"
RELIEF = [(0, "#272a23"), (255, "#eee8d7")]


def blocks(bounds, resolution, block_size=1100):
    width = round((bounds[2] - bounds[0]) / resolution)
    height = round((bounds[3] - bounds[1]) / resolution)
    for row in range(0, height, block_size):
        for col in range(0, width, block_size):
            w, h = min(block_size, width - col), min(block_size, height - row)
            west, north = bounds[0] + col * resolution, bounds[3] - row * resolution
            yield row, col, w, h, (west, north - h * resolution, west + w * resolution, north)


def geotiff_from_response(contents, extent, width, height):
    dataset = None
    gdal.FileFromMemBuffer("/vsimem/al20-reference.tif", contents)
    try:
        dataset = gdal.Open("/vsimem/al20-reference.tif", gdal.GA_ReadOnly)
        warped = gdal.Warp(
            "", dataset, format="MEM", dstSRS="EPSG:25830", outputBounds=extent,
            width=width, height=height, resampleAlg="bilinear", dstNodata=NODATA, outputType=gdal.GDT_Float32,
        )
        return warped.ReadAsArray()
    finally:
        dataset = None
        gdal.Unlink("/vsimem/al20-reference.tif")


def pack_terrain(writer, region, fetch, selected=None, *, stage=print):
    specifications = (
        ("elevation", "Elevation", "", DEM, "m"),
        ("hillshade", "Shaded relief", "hillshade", RELIEF, ""),
        ("slope", "Slope", "slope", SLOPE, "°"),
        ("aspect", "Slope aspect", "aspect", ASPECT, "°"),
    )
    if selected:
        specifications = tuple(spec for spec in specifications if spec[0] in selected)
    existing = {key: writer.asset("al20-" + key) for key, *_ in specifications}
    extent = normalized_bounds(region["utm"], 20)
    width = round((extent[2] - extent[0]) / 20)
    height = round((extent[3] - extent[1]) / 20)
    if not all(existing.values()):
        values = np.full((height, width), NODATA, dtype=np.float32)
        windows = list(blocks(extent, 20, 800))
        for i, (row, col, w, h, bounds) in enumerate(windows, 1):
            stage(f"IGN elevation · reading tile {i} of {len(windows)}")
            west, south, east, north = bounds
            query = {
                "SERVICE": "WCS", "VERSION": "2.0.1", "REQUEST": "GetCoverage", "COVERAGEID": "Elevacion25830_5",
                "SUBSET": [f"x({west},{east})", f"y({south},{north})"], "FORMAT": "image/tiff", "SCALEFACTOR": ".25",
            }
            contents = fetch(ELEVATION, query)
            values[row:row+h, col:col+w] = geotiff_from_response(contents, bounds, w, h)
        source = make_raster(extent, values, names=["Elevation"], units=["metres"])
        mask = cutline_mask(region["cutline"], extent, width, height)
        for key, title, process, palette, unit in specifications:
            if existing[key]:
                continue
            stage(f"Rendering {title.lower()} from IGN elevation")
            if process:
                derivative = gdal.DEMProcessing("", source, process, format="MEM", computeEdges=True)
                cells = derivative.ReadAsArray().astype(np.float32)
                source_nodata = derivative.GetRasterBand(1).GetNoDataValue()
                if source_nodata is not None:
                    cells[cells == source_nodata] = NODATA
            else:
                cells = values.copy()
            cells[~mask] = NODATA
            analysis = make_raster(extent, cells, names=[title], units=[unit])
            existing[key] = pack_raster(writer, "al20-" + key, analysis, frame(), region["bounds"], 13, palette=palette)
    return [
        layer(key, title, GROUP_TERRAIN, "static", [existing[key]], "IGN / CNIG · MDT05", ELEVATION,
              note="Regional 20 m extract of the IGN elevation dataset."
              if not process else "Derived on the regional 20 m elevation grid.",
              resolution="20 m", legend=ramp_legend(palette, unit))
        for key, title, process, palette, unit in specifications
    ]


def pack_aerial(writer, region, fetch, selected=None, *, stage=print):
    extent = normalized_bounds(region["utm"], 10)
    width = round((extent[2] - extent[0]) / 10)
    height = round((extent[3] - extent[1]) / 10)
    mask = cutline_mask(region["cutline"], extent, width, height)
    output = []
    for key, title, endpoint, source_layer, captured, label in (
        ("al20-pnoa-current", "Aerial photo mosaic", PNOA_CURRENT, "OI.OrthoimageCoverage", "", ""),
        ("al20-ams-series-b", "Historic aerial photograph", PNOA_HISTORIC, "AMS_1956-1957", "1956-01-01", "1956–57 · American Series B"),
    ):
        if selected and key not in selected:
            continue
        existing = writer.asset(key)
        if not existing:
            pixels = np.zeros((4, height, width), dtype=np.uint8)
            windows = list(blocks(extent, 10, 1600))
            for i, (row, col, w, h, bounds) in enumerate(windows, 1):
                stage(f"{title} · reading IGN tile {i} of {len(windows)}")
                query = {
                    "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetMap", "LAYERS": source_layer,
                    "STYLES": "", "SRS": "EPSG:25830", "BBOX": ",".join(map(str, bounds)),
                    "WIDTH": w, "HEIGHT": h, "FORMAT": "image/png", "TRANSPARENT": "TRUE",
                }
                with Image.open(BytesIO(fetch(endpoint, query))) as image:
                    if image.size != (w, h):
                        raise ValueError(f"{title} returned an unexpected map size.")
                    pixels[:, row:row+h, col:col+w] = np.asarray(image.convert("RGBA")).transpose(2, 0, 1)
            stage(f"Rendering {title.lower()}")
            pixels[3] *= mask
            dataset = make_raster(extent, pixels, nodata=None)
            dataset.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
            existing = pack_raster(writer, key, dataset, frame(captured, label), region["bounds"], 14, rgb=True)
        note = "1956–57 U.S. Army Map Service campaign clipped to the study area." if captured else "Current IGN mosaic. The flight date varies across the map."
        output.append(layer(key, title, GROUP_VEGETATION, "event" if captured else "static", [existing], "IGN / CNIG · PNOA",
                            endpoint, resolution="10 m", note=note))
    return output
