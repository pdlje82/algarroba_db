"""Build the two Gádor restoration references from the local fire archive and public sources.

The 2016 marker locates a hill. The Terque outline is a geographic intersection.
Neither one identifies planted or treated pixels. No imagery imports are needed.
"""
import argparse
import json
from pathlib import Path
from urllib.request import urlopen

from osgeo import ogr
from archive import data_directory, read_record
from geodata import transform_geometry
from regional_fire_data import REGIONAL_FIRES

FOREST_SERVICE = (
    "https://www.juntadeandalucia.es/medioambiente/mapwms/REDIAM_WFS_Patrimonio_Natural"
    "?SERVICE=WFS&VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=ms:montes_publicos"
    "&SRSNAME=EPSG:25830&BBOX=521000,4077000,543000,4097000,EPSG:25830&OUTPUTFORMAT=application/json"
)
FOREST_CATALOGUE = ("https://www.juntadeandalucia.es/datosabiertos/portal/dataset/"
                    "catalogo-de-montes-publicos-de-andalucia-informacion-actualizada")
HILL = 1242368422
DOCUMENTS = {
    "restoration-2019-plan.pdf": "https://ws040.juntadeandalucia.es/webconsejos/cgobierno/transparencia/220111/documentos/8Acuerdo.pdf",
    "alhama-2015.pdf": "https://www.parlamentodeandalucia.es/webdinamica/portal-web-parlamento/pdf.do?id=109333&tipodoc=diario",
    "terque-2024.pdf": "https://www.parlamentodeandalucia.es/webdinamica/portal-web-parlamento/pdf.do?id=186696&tipodoc=diario",
    "sacromonte.json": "https://api.openstreetmap.org/api/0.6/node/1242368422.json",
    "terque-files.pdf": "https://www.juntadeandalucia.es/contratacion/document/download?refCode=2021-0000126562&refDoc=2021-0000126562-5"
}
# Public forests identified by the Junta, not all the municipalities that burned.
# Names and codes: https://www.juntadeandalucia.es/boja/2012/62/28
FORESTS = {
    "AL-30027-AY": "Monte del Pueblo",
    "AL-30050-AY": "Sierra de Gádor",
    "AL-11039-JA": "Cortijo de la Zarba",
}
OUTPUT = Path(__file__).parent / "data/gador-postfire.geojson"


def sources(folder, offline):
    """Reuse the local snapshot, including the project documents for provenance."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in {"forest.json": FOREST_SERVICE, **DOCUMENTS}.items():
        target = folder / name
        if target.is_file() or offline:
            continue
        with urlopen(url, timeout=100) as response:
            raw = response.read(25_000_001)
        if len(raw) > 25_000_000 or (name.endswith(".pdf") and not raw.startswith(b"%PDF")):
            raise ValueError(f"Check the public source for {name}.")
        if name.endswith(".json"):
            json.loads(raw)
        target.write_bytes(raw)
    return read_record(folder / "forest.json"), read_record(folder / "sacromonte.json")


def alhama(osm):
    peak, = (node for node in osm["elements"] if node["type"] == "node" and node["id"] == HILL)
    if peak["tags"]["name"] != "Cerro de Sacromonte" or not (
            -2.58 < peak["lon"] < -2.56 and 36.93 < peak["lat"] < 36.95):
        raise ValueError("Check the Sacromonte landmark.")
    return dict(type="Feature", geometry=dict(type="Point", coordinates=[peak["lon"], peak["lat"]]),
                properties=dict(id="sacromonte-2016", group="restoration", evidence="location",
                    name="Cerro de Sacromonte", start="2016-11-01", period="Nov 2016 · after the 2014 fire",
                    areaHa=37.08, status="Erosion control",
                    detail="Work on the south and east slopes used burnt wood to slow runoff and favour natural recovery. "
                           "The point marks the hilltop. The treated boundary is unknown.",
                    method="The 2015 plan specified erosion control and natural regeneration. "
                           "Work was reported underway in November 2016.",
                    source="Novápolis · works report",
                    url="https://novapolis.es/comienza-la-restauracion-del-pinar-de-alhama-arrasado-por-el-fuego/",
                    secondarySource="Andalusian Parliament · 2015, p. 78", secondaryUrl=DOCUMENTS["alhama-2015.pdf"]+"#page=78",
                    mapSource="© OpenStreetMap contributors · hilltop", mapUrl=f"https://www.openstreetmap.org/node/{HILL}"))


def terque(catalogue, fires):
    if catalogue["crs"]["properties"]["name"].split(":")[-1] != "25830":
        raise ValueError("Expected public forests in ETRS89 / UTM 30N.")
    fire, = (r for r in fires["features"] if r["id"] == "terque-2019-07-13")
    fire_info = fire["properties"]
    if fire_info["sourceRecordId"] != "EMSR370_AOI01_GRA":
        raise ValueError("Check the source of the Terque fire perimeter before updating.")
    burn = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(fire["geometry"])).MakeValid(), 4326, 25830)
    overlaps = {}
    for forest in catalogue["features"]:
        props = forest["properties"]
        code = props["codigo_ja"]
        if code not in FORESTS:
            continue
        if code in overlaps or props["nombre"] != FORESTS[code]:
            raise ValueError("The public forest register has changed.")
        polygon = ogr.CreateGeometryFromJson(json.dumps(forest["geometry"])).MakeValid()
        intersection = polygon.Intersection(burn)
        if intersection is None or intersection.IsEmpty() or intersection.GetArea() <= 0:
            raise ValueError("Check fire and public forest overlap.")
        overlaps[code] = intersection
    if overlaps.keys() != FORESTS.keys():
        raise ValueError("Missing one or more named public forests.")
    outline = None
    for code in sorted(overlaps):
        outline = overlaps[code].Clone() if outline is None else outline.Union(overlaps[code])
    if not outline.IsValid() or outline.GetGeometryName() not in ("POLYGON", "MULTIPOLYGON"):
        raise ValueError("Invalid reference outline.")
    area = round(outline.GetArea()/10000, 2)
    geometry = transform_geometry(outline.SimplifyPreserveTopology(1), 25830, 4326)
    return dict(type="Feature", geometry=json.loads(geometry.ExportToJson(["COORDINATE_PRECISION=7"])),
                properties=dict(id="terque-2022", group="restoration", evidence="context",
                    name="Terque · Huécija · Enix", start="2022-04-01", period="Apr 2022 – Jan 2024 · after the 2019 fire",
                    areaHa=area, forests=sorted(FORESTS), status="Post-fire works",
                    detail="The dots outline the fire inside three public forests named in the project. "
                           "Crews built erosion barriers. Actual work and planting boundaries are unknown.",
                    method="Intersected the Copernicus fire perimeter with Monte del Pueblo, Sierra de Gádor and Cortijo "
                           "de la Zarba in the 2026 forest register. The project reported over 700 ha of work. "
                           "Planting was in the plan. Its extent is unconfirmed.",
                    source="Andalusian Parliament · 2024, p. 32", url=DOCUMENTS["terque-2024.pdf"]+"#page=32",
                    secondarySource="Junta de Andalucía · plan", secondaryUrl=DOCUMENTS["restoration-2019-plan.pdf"]+"#page=2",
                    mapSource="REDIAM · public forests (CC BY 4.0)", mapUrl=FOREST_CATALOGUE,
                    fireSource="Copernicus EMS · EMSR370", fireUrl=fire_info["sourceUrl"],
                    reportSource="Europa Press · field progress",
                    reportUrl="https://www.europapress.es/esandalucia/almeria/noticia-restauracion-sierra-gador-almeria-incendio-2019-marcha-buen-ritmo-primeras-actuaciones-20220831150034.html"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    root = data_directory()
    forests, osm = sources(root / "sources/andarax/gador/postfire", parser.parse_args().offline)
    features = [alhama(osm), terque(forests, read_record(root / REGIONAL_FIRES))]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(dict(type="FeatureCollection", features=features),
                                 ensure_ascii=False, separators=(",", ":"))+"\n", encoding="utf-8")
    print("Gádor post-fire references", features[1]["properties"]["areaHa"], "ha of fire/forest overlap")
