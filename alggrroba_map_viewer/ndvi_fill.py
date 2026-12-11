"""Metadata shared by the viewer and the offline NDVI compositor."""

from hashlib import sha256

from archive import read_manifest

LAYER = "ndvi-filled"
COMMAND = "andarax-ndvi-filled"
ARCHIVE = "andarax.ndvi-filled.sqlite"
PREVIEW_ARCHIVE = "andarax.ndvi-preview.sqlite"
PREVIEW_PREFIX = LAYER + "-preview-"
FRESH_DAYS = 45
SEED_DAYS = 45


def observations(manifest):
    source = next((layer for layer in manifest.get("layers", ()) if layer["id"] == "ndvi"), None)
    if source is None:
        return []
    return sorted((frame for frame in source["frames"] if frame.get("values", {}).get("path")),
                  key=lambda frame: frame["captured"])


def observation_key(frame):
    return frame["captured"], frame["asset"], frame["values"]["path"]


def signature(frames):
    return sha256(repr([observation_key(frame) for frame in frames]).encode()).hexdigest()[:20]


def published_product(root):
    for name in (ARCHIVE, PREVIEW_ARCHIVE):
        path = root / name
        if path.is_file():
            manifest = read_manifest(path)
            if manifest["layers"][0]["frames"]:
                return manifest
    return {}
