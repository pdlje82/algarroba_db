"""Original Sentinel-2 observation keys shared by monthly, wildfire and gap screening."""

from hashlib import sha256

# Retired products, identified only for migration and archive maintenance.
LAYER = "ndvi-filled"
COMMAND = "andarax-ndvi-filled"
ARCHIVE = "andarax.ndvi-filled.sqlite"
PREVIEW_ARCHIVE = "andarax.ndvi-preview.sqlite"
PREVIEW_PREFIX = LAYER + "-preview-"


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
