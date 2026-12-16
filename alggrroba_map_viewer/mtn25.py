"""An offline, 1:25,000-scale IGN reference for the approved study area."""

from archive import read_manifest

COMMAND = "andarax-mtn25"
ARCHIVE = "andarax.mtn25.sqlite"
LAYER = "mtn25"
PREFIX = "andarax-mtn25-"
TITLE = "IGN topography · 1:25,000"
SOURCE = "https://centrodedescargas.cnig.es/CentroDescargas/mtn25-raster"


def ready_reference(root, bounds):
    path = root / ARCHIVE
    if not path.is_file():
        return None
    reference = read_manifest(path)
    west, south, east, north = reference["bounds"]
    if west <= bounds[0] and south <= bounds[1] and east >= bounds[2] and north >= bounds[3]:
        return reference
    return None


def attach_reference(root, manifest):
    """Retire the coarse backdrop only in the public Andarax view.

    Its asset remains an internal part of the original observation database.
    Updating that archive can never put the retired map back in the viewer.
    """
    retired = {"topography", "topography-wide"}
    for key in ("layers", "layerCatalog"):
        if key in manifest:
            manifest[key] = [item for item in manifest[key] if item["id"] not in retired | {LAYER}]
    reference = ready_reference(root, manifest["bounds"])
    if reference:
        manifest["layers"].extend(reference["layers"])
        manifest["revision"] += "-" + reference["revision"]
    replacement = LAYER if reference else next((item["id"] for item in manifest["layers"] if item.get("frames")), None)
    if reference or manifest.get("base") in retired:
        manifest["base"] = replacement
    if manifest.get("defaultLayer") in retired:
        manifest["defaultLayer"] = replacement
    return reference


def build_reference(root, target):
    # QGIS dependencies are only needed by the command, never the web server.
    from mtn25_region import build
    build(root, target, read_manifest(root / "andarax.sqlite"))
