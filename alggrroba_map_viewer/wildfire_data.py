"""Data contracts for the local Andarax wildfire overlay, NDVI and import status."""

from math import isfinite
from pathlib import Path

from archive import read_manifest, read_record

COMMAND = "andarax-wildfires"
DIRECTORY = Path("sources/andarax/wildfires")
CATALOG = DIRECTORY / "catalog.json"
PROGRESS = DIRECTORY / "progress.json"
HISTORY = "andarax.ndvi-history.sqlite"
HISTORY_LAYER = "ndvi-history"
COMPARISONS = "andarax.wildfire-ndvi.sqlite"
COMPARISON_LAYER = "wildfire-ndvi"
SETTINGS = "map-viewer-settings.json"
NOTICE_SECONDS = 4

REDIAM = "https://www.ideandalucia.es/catalogo/inspire/srv/api/records/933fa6f2-1316-4e99-9baa-49c86d0cfc0c"
EFFIS = "https://forest-fire.emergency.copernicus.eu/applications/data-and-services"
CEMS = "https://mapping.emergency.copernicus.eu/activations/EMSR370/"
GLOBFIRE = "https://gwis.jrc.ec.europa.eu/apps/country.profile/downloads"


def product(root, filename, base, *, vector=False):
    path = root / filename
    if not path.is_file() or not base:
        return {}
    payload = read_record(path) if vector else read_manifest(path)
    return payload if payload.get("boundary") == base.get("boundary") else {}


def notice_seconds(root):
    try:
        value = read_record(root / SETTINGS).get("wildfireNoticeSeconds")
        if type(value) in (int, float) and isfinite(value) and value > 0:
            return value
    except (OSError, ValueError, OverflowError, AttributeError):
        pass
    return NOTICE_SECONDS


def wildfire_payload(root, base):
    saved = product(root, CATALOG, base, vector=True)
    compared = product(root, COMPARISONS, base).get("comparisons", {})
    by_id = {}
    visible = []
    for feature in saved.get("features", []):
        visible.append({key: value for key, value in feature.items() if key != "sourceGeometry"})
        fire = feature["properties"]
        entry = compared.get(fire["id"])
        if entry and entry["eventRevision"] == fire["eventRevision"]:
            by_id[fire["id"]] = entry
    return {"type": "FeatureCollection", "features": visible, "comparisons": by_id,
            "coverage": saved.get("coverage", {}), "revision": saved.get("revision")}


def extend_saved_series(layer, history):
    historical = history["layers"][0]
    return {**layer, "title": "Greenness · NDVI since 2008 (Landsat / Sentinel-2)", "mixedCadence": True,
            "historicalThrough": history["end"], "historyOverlap": history["overlap"],
            "historicalSourceUrl": historical["sourceUrl"],
            "frames": [*historical["frames"], *layer["frames"]], "note": historical["note"] + " From 2017, " + layer["note"]}


def archive_for_asset(asset):
    if asset.startswith(HISTORY_LAYER + "-"):
        return HISTORY, HISTORY_LAYER
    if asset.startswith(COMPARISON_LAYER + "-"):
        return COMPARISONS, COMPARISON_LAYER
    return None
