"""Shared file names and metadata for Andarax's regular NDVI series."""

from datetime import date

from andarax_boundary import compatible_boundary
from archive import read_manifest

COMMAND = "andarax-ndvi-series"
START = date(2017, 1, 1)
MIRROR_START = date(2020, 1, 1)
PERIOD_DAYS = 3
MAX_SPAN = 28
METHOD = "three-day-ndvi-v1"
REPORTS = "sources/andarax/ndvi-series"
MONTHLY_START = date(2008, 1, 1)
MONTHLY_LAYER = "ndvi-monthly-fused"
SOURCES = ("saved", "hls", "monthly")
TITLES = {"saved": "Greenness · 3-day NDVI (saved Sentinel-2)", "hls": "Greenness · 3-day NDVI (HLS)",
          "monthly": "Greenness · Monthly NDVI since 2008"}


def layer_id(source):
    return MONTHLY_LAYER if source == "monthly" else f"ndvi-3day-{source}"


def archive_name(source):
    return f"andarax.{layer_id(source)}.sqlite"


def report_name(source, revision):
    return f"ndvi-validation-{source}-{revision}.json"


def source_for_layer(layer):
    return next((source for source in SOURCES if layer == layer_id(source)), None)


def source_for_asset(asset):
    return next((source for source in SOURCES if asset.startswith(layer_id(source) + "-")), None)


def ready_series(root, source, base):
    path = root / archive_name(source)
    if path.is_file() and base:
        product = read_manifest(path)
        if source == "monthly":
            if product["boundary"] != base["boundary"] or not product.get("monthlyRelease"):
                return {}
        if compatible_boundary(base, product) and product["layers"][0]["frames"]:
            return product
    return {}
