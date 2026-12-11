"""Metadata and display colors shared by the viewer and NDVI compositor."""

from hashlib import sha256
from struct import pack, unpack_from
from zlib import crc32

from archive import read_manifest

LAYER = "ndvi-filled"
COMMAND = "andarax-ndvi-filled"
ARCHIVE = "andarax.ndvi-filled.sqlite"
PREVIEW_ARCHIVE = "andarax.ndvi-preview.sqlite"
PREVIEW_PREFIX = LAYER + "-preview-"
FRESH_DAYS = 45
SEED_DAYS = 45
COLORS_PER_AGE = 85


def remove_age_tint(tile):
    """Reuse the NDVI colors for the two tinted groups in an indexed PNG."""
    if not tile.startswith(b"\x89PNG\r\n\x1a\n") or tile[25:26] != b"\x03":
        return tile
    offset = 8
    while offset + 12 <= len(tile):
        size, kind = unpack_from(">I4s", tile, offset)
        end = offset + 8 + size
        if end + 4 > len(tile) or kind in (b"IDAT", b"IEND"):
            break
        if kind == b"PLTE":
            if size != (1 + 3 * COLORS_PER_AGE) * 3:
                break
            start = offset + 8
            # Index zero is transparent. The next three groups share the same NDVI bins.
            normal = tile[start + 3:start + 3 + COLORS_PER_AGE * 3]
            chunk = kind + tile[start:start + 3] + normal * 3
            return tile[:offset + 4] + chunk + pack(">I", crc32(chunk)) + tile[end + 4:]
        offset = end + 4
    return tile


def gap_fill_note(preview=False):
    note = "The most recent clear observation fills gaps. Early maps can also use later observations."
    return "Preview from saved captures. Nearby scenes are checked for the full build. " + note if preview else note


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
