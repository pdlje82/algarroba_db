"""Import the existing, locally clipped Alhama QField map package."""

from contextlib import closing
import csv
from hashlib import file_digest
from io import BytesIO
import json
from pathlib import Path
import shutil
import unicodedata

from archive import ArchiveWriter, readonly
from geodata import (
    ANALYSIS_CRS, ASPECT, DEM, NDVI, RUNOFF, SLOPE, crs, encode_display_tiles, lonlat_bounds,
    pack_raster, ramp_legend, raster_bounds, rectangle, transform_geometry,
)
from osgeo import gdal, ogr
from PIL import Image

IGN = "https://www.ign.es/"
PNOA = "https://www.ign.es/wms-inspire/pnoa-ma"
SENTINEL = "https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a"
LAND_COVER = "https://www.juntadeandalucia.es/datosabiertos/portal/dataset/mapa-de-usos-del-suelo-y-coberturas-vegetales-de-andalucia-2007"
HYDRO = "https://servicios.idee.es/wfs-inspire/hidrografia"
SOILS = "https://www.miteco.gob.es/es/biodiversidad/temas/desertificacion-restauracion/lucha-contra-la-desertificacion/lch_lucdeme.html"
STATION = "https://www.aemet.es/es/eltiempo/observacion/ultimosdatos?k=and&l=6312E&w=2"

GROUP_TERRAIN = "Landscape, terrain and soils"
GROUP_WATER = "Water, moisture and climate"
GROUP_VEGETATION = "Vegetation and ecosystem condition"
GROUP_BASE = "Reference maps"

COVER_COLORS = {
    "Scrub": "#909b53",
    "Grassland": "#b2b66f",
    "Crops and farm mosaics": "#d9bc6e",
    "Greenhouses": "#e6ceaf",
    "Woodland": "#4c7957",
    "Water and riparian land": "#6192ae",
    "Built land and infrastructure": "#b77164",
    "Mines and construction": "#967b72",
    "Bare or sparsely vegetated": "#bda885",
    "Other mapped cover": "#9e99ac",
}


def layer(layer_id, title, group, kind, frames, source, url, *, note="", legend=None, resolution=None, **extra):
    return {
        "id": layer_id, "title": title, "group": group, "kind": kind, "frames": frames,
        "source": source, "sourceUrl": url, "note": note, "legend": legend or [],
        "resolution": resolution, **extra,
    }


def frame(captured="", label="", **extra):
    return {"captured": captured, "label": label, **extra}


def geojson(geometry):
    return json.loads(geometry.ExportToJson())


def save_vector_values(writer, path):
    with path.open("rb") as source:
        digest = file_digest(source, "sha256").hexdigest()
    relative = Path("values") / writer.target.stem / f"reference-{digest[:16]}.gpkg"
    target = writer.target.parent / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        temp = target.with_suffix(".tmp")
        shutil.copyfile(path, temp)
        temp.replace(target)
    return relative.as_posix()


def qgis_painter(map_layer):
    from qgis.PyQt.QtCore import QByteArray, QBuffer, QIODevice, QSize, Qt
    from qgis.PyQt.QtGui import QColor
    from qgis.core import QgsCoordinateReferenceSystem, QgsMapRendererParallelJob, QgsMapSettings, QgsRectangle

    def paint(extent, width, height):
        settings = QgsMapSettings()
        settings.setLayers([map_layer])
        settings.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        settings.setBackgroundColor(QColor(Qt.transparent))
        settings.setOutputSize(QSize(width, height))
        settings.setExtent(QgsRectangle(*extent))
        job = QgsMapRendererParallelJob(settings)
        job.start()
        job.waitForFinished()
        if job.errors():
            raise ValueError(f"{map_layer.name()}: {job.errors()[0].message}")
        output = QByteArray()
        buffer = QBuffer(output)
        buffer.open(QIODevice.WriteOnly)
        if not job.renderedImage().save(buffer, "PNG"):
            raise ValueError(f"Unable to render {map_layer.name()}.")
        return Image.open(BytesIO(bytes(output))).convert("RGBA")
    return paint


def classify_cover(value):
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    if "PLASTICO" in text:
        return "Greenhouses"
    if "CULTIVO" in text or "OLIVAR" in text or "AGRICOL" in text:
        return "Crops and farm mosaics"
    if "MATORRAL" in text:
        return "Scrub"
    if any(word in text for word in ("VEGETACION DE RIBERA", "CAUCE", "HUMEDAL", "AGUA", "EMBALSE")):
        return "Water and riparian land"
    if "PASTIZAL" in text or "PASTO" in text:
        return "Grassland"
    if any(word in text for word in ("ARBOL", "BOSQUE", "FORESTAL", "QUERCUS", "CONIFER", "ENCINAR")):
        return "Woodland"
    if any(word in text for word in ("MINER", "CONSTRUCC", "CANTERA")):
        return "Mines and construction"
    if any(word in text for word in ("URBAN", "EDIFIC", "INFRAESTRUCTURA", "INDUSTRIAL")):
        return "Built land and infrastructure"
    if any(word in text for word in ("ROCA", "EROSION", "SUELO", "ESPACIOS ABIERTOS")):
        return "Bare or sparsely vegetated"
    return "Other mapped cover"


def historic_renderer(original, field):
    from qgis.core import QgsCategorizedSymbolRenderer, QgsFillSymbol, QgsRendererCategory
    output = original.clone()
    strings = sorted(str(value) for value in original.uniqueValues(original.fields().indexOf(field)) if value)
    categories = []
    for value in strings:
        symbol = QgsFillSymbol.createSimple({"color": COVER_COLORS[classify_cover(value)], "outline_style": "no"})
        categories.append(QgsRendererCategory(value, symbol, value))
    output.setRenderer(QgsCategorizedSymbolRenderer(field, categories))
    return output


def vector_layer(project, table):
    for candidate in project.mapLayers().values():
        if candidate.source().endswith("layername=" + table) and candidate.isValid():
            return candidate
    raise ValueError(f"Missing QField vector layer {table}.")


def vector_pack(writer, project, folder, bounds, wide_bounds):
    from qgis.core import QgsApplication

    app = QgsApplication.instance()
    if app is None:
        app = QgsApplication([], False)
        app.initQgis()
    if not project.read(str(folder / "Algarroba_Alhama_Seasonal.qgz")):
        raise ValueError("The Alhama QGIS project could not be opened.")
    vectors = save_vector_values(writer, folder / "data" / "reference.gpkg")
    out = []
    for layer_id, title, group, source, url, note in (
        ("soils", "Regional soils", GROUP_TERRAIN, "MITECO · LUCDEME (2004)", SOILS,
         "Original map scale 1:100,000. Each mapped unit has a dominant soil and associated inclusions."),
        ("watercourses", "Mapped watercourses", GROUP_WATER, "IGN / CNIG · INSPIRE hydrography", HYDRO,
         "Named and unnamed channels. Generalized connections have a dotted line."),
    ):
        map_layer = vector_layer(project, layer_id)
        categories = getattr(map_layer.renderer(), "categories", lambda: [])()
        legend = [{"text": category.label(), "color": category.symbol().color().name()} for category in categories]
        asset = encode_display_tiles(writer, layer_id, frame(), bounds, 15, qgis_painter(map_layer))
        out.append(layer(layer_id, title, group, "static", [asset], source, url,
                         note=note, legend=legend, values={"path": vectors, "table": layer_id, "crs": "25830"}))
    cover = vector_layer(project, "land_cover")
    land_frames = []
    for year in (1956, 1977, 1984, 1999, 2003, 2007):
        field = f"cover_{year}"
        map_layer = cover if year == 2007 else historic_renderer(cover, field)
        land_frames.append(encode_display_tiles(
            writer, f"cover-{year}",
            frame(f"{year}-01-01", str(year), values={"path": vectors, "table": "land_cover", "column": field, "crs": "25830"}),
            bounds, 15, qgis_painter(map_layer),
        ))
    out.append(layer("land-cover", "Land-cover surveys", GROUP_VEGETATION, "event", land_frames,
                     "Junta de Andalucía · REDIAM MUCVA25", LAND_COVER,
                     note="Historic source classes are preserved in the GeoPackage. The map groups related classes for display.",
                     legend=[{"text": key, "color": color} for key, color in COVER_COLORS.items()]))
    station = vector_layer(project, "weather_station")
    asset = encode_display_tiles(writer, "ragol-station", frame(), wide_bounds, 15, qgis_painter(station))
    source_gpkg = folder / "data" / "reference.gpkg"
    with closing(readonly(source_gpkg)) as connection:
        connection.row_factory = __import__("sqlite3").Row
        days = [dict(row) for row in connection.execute("SELECT day,rain_mm,min_c,mean_c,max_c FROM weather_days ORDER BY day")]
    ds = ogr.Open(str(source_gpkg))
    feature = ds.GetLayerByName("weather_station").GetNextFeature()
    position = transform_geometry(feature.GetGeometryRef(), ANALYSIS_CRS, 4326).GetPoint_2D(0)
    out.append(layer("ragol", "Rágol weather station", GROUP_WATER, "station", [asset],
                     "AEMET station 6312E", STATION, note="Daily station observations in the field-map package.",
                     position=position, days=days, values={"path": vectors, "table": "weather_days"}))
    return app, out


def build_alhama(folder, target, *, resume=False):
    from qgis.core import QgsProject

    raster_folder = folder / "data"
    topo = gdal.Open(str(raster_folder / "topographic.tif"))
    wide = gdal.Open(str(raster_folder / "context.tif"))
    utm_bounds = raster_bounds(gdal.Open(str(raster_folder / "slope.tif")))
    bounds = lonlat_bounds(utm_bounds)
    boundary = geojson(transform_geometry(rectangle(utm_bounds), ANALYSIS_CRS, 4326))
    wide_bounds = lonlat_bounds(raster_bounds(wide))
    with ArchiveWriter(target, resume=resume) as writer:
        layers = [
            layer("topography", "Topographic map", GROUP_BASE, "static",
                  [pack_raster(writer, "topo-local", topo, frame(), bounds, 15, rgb=True, retain=False)],
                  "IGN / CNIG", IGN, note="Detailed map around Alhama de Almería."),
            layer("topography-wide", "Wider topography", GROUP_BASE, "static",
                  [pack_raster(writer, "topo-wide", wide, frame(), wide_bounds, 14, rgb=True, retain=False)],
                  "IGN / CNIG", IGN, note="The wider map extends to Rágol."),
        ]
        for asset_id, title, filename, group, palette, unit, res, source, url, note in (
            ("elevation", "Elevation", "terrain", GROUP_TERRAIN, DEM, "m", "5 m", "IGN · MDT05", IGN, "Metres above sea level."),
            ("relief", "Shaded relief", "relief", GROUP_TERRAIN, [(0, "#272a23"), (255, "#ece5d1")], "", "5 m", "IGN · derived from MDT05", IGN, "Shading derived from the elevation grid."),
            ("slope", "Slope", "slope", GROUP_TERRAIN, SLOPE, "°", "5 m", "IGN · derived from MDT05", IGN, "Steepness in degrees."),
            ("aspect", "Slope aspect", "aspect", GROUP_TERRAIN, ASPECT, "°", "5 m", "IGN · derived from MDT05", IGN, "Downslope direction clockwise from north."),
            ("runoff", "Potential runoff paths", "runoff", GROUP_WATER, RUNOFF, "ha", "5 m", "IGN · model derived from MDT05", IGN,
             "Terrain-derived flow routes with at least two hectares of modelled upstream area."),
        ):
            print(f"Preparing {title}", flush=True)
            data = gdal.Open(str(raster_folder / (filename + ".tif")))
            if asset_id == "relief" and data.RasterCount >= 3:
                packed = pack_raster(writer, asset_id, data, frame(), bounds, 15, rgb=True)
            else:
                packed = pack_raster(writer, asset_id, data, frame(), bounds, 15, palette=palette)
            layers.append(layer(asset_id, title, group, "static", [packed], source, url, note=note,
                                legend=ramp_legend(palette, unit), resolution=res))

        aerial = []
        for asset, captured, label, file, zoom in (
            ("aerial-1956", "1956-01-01", "1956–57 · American Series B", "aerial_1956_57.tif", 16),
            ("aerial-2022", "2022-07-01", "July 2022 · PNOA", "aerial.tif", 17),
        ):
            print(f"Preparing {label}", flush=True)
            aerial.append(pack_raster(writer, asset, raster_folder / file, frame(captured, label), bounds, zoom, rgb=True))
        layers.append(layer("aerial", "Aerial photographs", GROUP_VEGETATION, "event", aerial,
                            "IGN / CNIG · PNOA and historical flights", PNOA,
                            note="The historical and recent photographs are distinct aerial campaigns."))

        # Build QGIS project after GUI initialization. The project is local and rendered layer by layer.
        from qgis.core import QgsApplication
        app = QgsApplication([], False)
        app.initQgis()
        project = QgsProject.instance()
        _, vector_layers = vector_pack(writer, project, folder, bounds, wide_bounds)
        layers.extend(vector_layers)
        project.clear()

        with (folder / "Seasonal_scenes.csv").open(newline="", encoding="utf-8-sig") as file:
            scenes = list(csv.DictReader(file))
        ndvi_frames = []
        for record in scenes:
            captured = record["date"]
            spec = frame(captured, captured, coverage=round(float(record["valid_pct"]), 2),
                         sourceIds=[record["scene_id"]], acquisitionTimestamps=[record["utc"]], sourceUrl=record["source_url"])
            ndvi_frames.append(pack_raster(
                writer, f"ndvi-{captured}", raster_folder / "seasons" / record["raster"],
                spec, bounds, 14, palette=NDVI,
            ))
        for captured in ("2024-06-03", "2025-06-08"):
            item = f"S2B_30SWF_{captured.replace('-', '')}_0_L2A"
            ndvi_frames.append(pack_raster(
                writer, f"ndvi-{captured}", raster_folder / f"sentinel_{captured}.tif",
                frame(captured, captured, sourceIds=[item], sourceUrl=f"{SENTINEL}/items/{item}"),
                bounds, 14, palette=NDVI,
            ))
        ndvi_frames.sort(key=lambda item: item["captured"])
        layers.append(layer("ndvi", "Greenness · NDVI", GROUP_VEGETATION, "satellite", ndvi_frames, "Copernicus Sentinel‑2",
                            SENTINEL, resolution="10 m", legend=ramp_legend(NDVI),
                            note="This archive has four seasonal captures per year plus two June comparisons. Repeated slots reference the original capture."))
        station = next(item for item in layers if item["id"] == "ragol")
        writer.publish({
            "title": "Alhama de Almería",
            "subtitle": "Field-map archive · 8 × 8 km detailed coverage",
            "bounds": bounds, "boundary": boundary, "base": "topography-wide", "defaultLayer": "ndvi",
            "start": "2017-01-01", "end": ndvi_frames[-1]["captured"],
            "coverage": [["2017-01-01", ndvi_frames[-1]["captured"]]],
            "revision": "alhama-2", "layers": layers,
            "bookmarks": [{"label": "Alhama", "position": [-2.57, 36.956], "zoom": 13},
                          {"label": "Rágol weather", "position": station["position"], "zoom": 13}],
        })
        print(f"Published {target} with {len(ndvi_frames)} observed Sentinel-2 dates.", flush=True)
