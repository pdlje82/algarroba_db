"""Published metadata for the screened Andarax acquisitions."""

from andarax_boundary import compatible_boundary
from archive import read_manifest

COMMAND = "andarax-ndvi-extra"
ARCHIVE = "andarax.ndvi-extra.sqlite"
PREFIX = "ndvi-extra-"
REPORT_DIR = "sources/andarax/ndvi-screening"
PROGRESS_NAME = "ndvi-extra-progress.json"
LANDSAT_PROGRESS = "landsat-preliminary-progress.json"
LANDSAT_CHECKPOINTS = "landsat-preliminary.sqlite"
LANDSAT_FILES = ("landsat-opportunities.csv", "landsat-opportunities.tif")


def with_extra_observations(root, base):
    path = root / ARCHIVE
    if not base or not path.is_file():
        return base
    product = read_manifest(path)
    if not compatible_boundary(base, product) or not product["layers"][0]["frames"]:
        return base
    extra = product["layers"][0]
    original = next((layer for layer in base["layers"] if layer["id"] == "ndvi"), None)
    frames = {frame["captured"]: frame for frame in extra["frames"]}
    if original:
        frames.update((frame["captured"], frame) for frame in original["frames"])
    combined = {**(original or extra), "frames": sorted(frames.values(), key=lambda frame: frame["captured"]),
                "hasSupplementalCaptures": any(frame.get("supplemental") for frame in frames.values())}
    layers = [combined if layer["id"] == "ndvi" else layer for layer in base["layers"]]
    if not original:
        layers.append(combined)
    return {**base, "layers": layers, "revision": base["revision"] + "-" + product["revision"]}
