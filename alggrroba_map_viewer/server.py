"""Serve the offline viewer and its local import controls."""

import argparse
import base64
from collections import Counter
from contextlib import closing
import errno
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import re
from os import fstat
import secrets
import shutil
from pathlib import Path
import socket
import sqlite3
from threading import Event, Thread
from urllib.parse import unquote, urlsplit
import webbrowser

from archive import TOKEN, PreparationBusy, data_directory, read_manifest, read_record, readonly
import analysis_progress
import eco_api
import regional_jobs
import regional_runtime
from regional_fire_data import comparison_archive, regional_wildfires
from camera_positions import CameraConflict, read_positions, store_position
from import_products import GROUP_VEGETATION, LAYER_CATALOG
from map_notes import NoteConflict, read_notes, store_note
from osm_settings import read_osm_settings, store_osm_settings
from study_area import read_preview, store_preview
from terrain import (ACTIONS as TERRAIN_ACTIONS, ENDPOINT as TERRAIN_ENDPOINT, TILE_PATH as TERRAIN_TILE,
                     control as terrain_control, terrain_status, terrain_tile)
from mtn25 import ARCHIVE as MTN25_ARCHIVE, PREFIX as MTN25_PREFIX, attach_reference
from ndvi_extras import ARCHIVE as EXTRA_ARCHIVE, LANDSAT_FILES, PREFIX as EXTRA_PREFIX, REPORT_DIR, with_extra_observations
from ndvi_series import (
    REPORTS as SERIES_REPORTS, SOURCES as SERIES_SOURCES, START as SERIES_START, TITLES as SERIES_TITLES,
    archive_name as series_archive, layer_id as series_layer, ready_series, report_name, source_for_asset, source_for_layer,
)
from satellite_import import (
    AREAS, import_status, products_for, save_product_preferences, start_extra_ndvi, start_import, start_series,
    start_wildfires,
)

from wildfire_data import (
    CATALOG as FIRE_CATALOG, COMPARISONS as FIRE_COMPARISONS, HISTORY as FIRE_HISTORY,
    archive_for_asset as fire_archive_for_asset, notice_seconds, product as fire_product, wildfire_payload,
)
from wildfire_labels import read_labels, store_label

ROOT = Path(__file__).resolve().parent
VIEWER_PORT = 8770
VIEWER_SERVER = "AlgarrobaMapViewer/33"
TRANSPARENT = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAQAAAAEACAYAAABccqhmAAABFUlEQVR4nO3BMQEAAADCoPVP7WsI'
    'oAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA6AwBPAABo9vSmwAAAABJRU5ErkJggg=='
)
CACHE_TILES = "public, max-age=31536000, immutable"
NOTES_ENDPOINT = "/api/map-notes"
STUDY_AREA_ENDPOINT = "/api/study-area"
CAMERAS_ENDPOINT = TERRAIN_ENDPOINT + "/cameras"
OSM_SETTINGS_ENDPOINT = TERRAIN_ENDPOINT + "/osm-settings"
WILDFIRE_LABELS_ENDPOINT = "/api/archives/andarax/wildfire-labels"
SAVED_ITEMS = {
    STUDY_AREA_ENDPOINT: ("study area selection", None, store_preview),
    NOTES_ENDPOINT: ("map note", "notes", store_note),
    CAMERAS_ENDPOINT: ("camera position", "positions", store_position),
    OSM_SETTINGS_ENDPOINT: ("OpenStreetMap setting", "settings", store_osm_settings),
    WILDFIRE_LABELS_ENDPOINT: ("wildfire label position", "positions", store_label),
}
IMPORT_ENDPOINTS = {f"/api/import/{area}": area for area in AREAS}
PREFERENCES_ENDPOINTS = {path + "/selection": area for path, area in IMPORT_ENDPOINTS.items()}
WILDFIRE_ENDPOINT = "/api/import/andarax/wildfires"
EXTRA_NDVI_ENDPOINT = "/api/import/andarax/extra-ndvi"
SERIES_ENDPOINTS = {f"/api/import/andarax/ndvi-series/{source}": source for source in SERIES_SOURCES}


def attach_series_provenance(root, series, source):
    """Expose audited input counts for the displayed revision, without opening raster files."""
    layer = series["layers"][0]
    details = layer.get("ndviSeries", {})
    archive = {"start": series["start"], "through": series["end"]}
    if series.get("preparedAt"):
        archive["preparedAt"] = series["preparedAt"]
    revision = series["revision"]
    if source in ("hls", "monthly") and isinstance(revision, str) and TOKEN.fullmatch(revision):
        try:
            report = read_record(root / SERIES_REPORTS / report_name(source, revision))
        except (OSError, ValueError):
            report = {}
        if isinstance(report, dict):
            if source == "hls" and not details.get("sourceArchive") and report.get("sourceArchive") in ("earthdata", "public-mirror"):
                layer = {**layer, "ndviSeries": {**details, "sourceArchive": report["sourceArchive"]}}
            source_dates = report.get("sourceDates")
            if source == "hls" and isinstance(source_dates, list):
                crops = set()
                for entry in source_dates:
                    if not isinstance(entry, dict) or not isinstance(entry.get("raster"), str):
                        continue
                    crop = Path(entry["raster"])
                    if crop.is_relative_to(SERIES_REPORTS) and ".." not in crop.parts and crop.suffix == ".tif":
                        crops.add(crop)
                if crops:
                    archive["inputCache"] = {"saved": sum((root / crop).is_file() for crop in crops), "recorded": len(crops)}
            sources = report.get("sources")
            if source == "monthly" and isinstance(sources, dict):
                families = ("landsat-5", "landsat-7", "landsat-8", "landsat-9", "sentinel-2", "hls")
                counts, ranges = sources.get("sourceCounts"), sources.get("sourceRanges")
                if isinstance(counts, dict):
                    archive["inputCounts"] = {key: counts[key] for key in families
                                              if type(counts.get(key)) is int and counts[key] >= 0}
                if isinstance(ranges, dict):
                    archive["inputRanges"] = {key: ranges[key] for key in families
                                              if isinstance(ranges.get(key), list) and len(ranges[key]) == 2
                                              and all(isinstance(day, str) and len(day) == 10 for day in ranges[key])}
    return {**layer, "archiveStatus": archive}


def add_andarax_products(root, manifest):
    manifest = with_extra_observations(root, manifest)
    manifest["layerCatalog"] = list(LAYER_CATALOG)
    manifest["layerCatalog"] += [
        {"id": series_layer(source), "title": SERIES_TITLES[source], "group": GROUP_VEGETATION} for source in SERIES_SOURCES
    ]
    manifest["dataRevision"] = manifest["revision"]
    history = fire_product(root, FIRE_HISTORY, manifest)
    fire_catalogue = fire_product(root, FIRE_CATALOG, manifest, vector=True)
    fire_comparisons = fire_product(root, FIRE_COMPARISONS, manifest)
    fire_revision = "-".join(item["revision"] for item in (fire_catalogue, history, fire_comparisons) if item)
    fire_sources = Counter(feature.get("properties", {}).get("source") for feature in fire_catalogue.get("features", ()))
    manifest["wildfires"] = {
        "available": bool(fire_catalogue), "revision": fire_revision, "noticeSeconds": notice_seconds(root),
        "sources": [{"name": source, "records": count} for source, count in fire_sources.most_common()
                    if isinstance(source, str) and source],
    }
    if history:
        manifest["wildfires"]["historyOverlap"] = history["overlap"]
    if fire_revision:
        manifest["revision"] += "-" + fire_revision
    revisions = {}
    selected = None
    for source in SERIES_SOURCES:
        series = ready_series(root, source, manifest)
        if series:
            layer = attach_series_provenance(root, series, source)
            if series["boundary"] != manifest["boundary"]:
                layer = {**layer, "note": layer["note"] + " This series and its coverage figures use the previous study outline."}
            manifest["layers"].append(layer)
            revisions[source] = series["revision"]
            manifest["revision"] += "-" + series["revision"]
            if selected is None or series["start"] <= str(SERIES_START):
                selected = layer["id"]
    if selected:
        manifest["defaultLayer"] = selected
    manifest["ndviSeriesRevisions"] = revisions
    reference = attach_reference(root, manifest)
    analysis_revision = eco_api.attach(root, manifest)
    if fire_revision or reference or analysis_revision:
        manifest["revision"] = sha256((manifest["revision"] + analysis_revision).encode()).hexdigest()[:24]
    return regional_runtime.attach(root, manifest)


class MapServer(ThreadingHTTPServer):
    daemon_threads = True
    # Both panes can request imagery, height tiles and vectors in the same frame.
    request_queue_size = 64
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def __init__(self, port, archives, build):
        self.archives = archives
        self.build = build
        self.import_token = secrets.token_urlsafe(24)
        super().__init__(("127.0.0.1", port), Handler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def catalog(self):
        return {
            "archives": [
                {"id": path.stem, "title": manifest["title"], "subtitle": manifest.get("subtitle", ""),
                 "satelliteCaptures": max((len(layer["frames"]) for layer in manifest["layers"]
                                           if layer.get("kind") == "satellite"), default=0)}
                for path, manifest in self.entries()
            ]
        }

    def entries(self):
        for path in sorted(self.archives.glob("*.sqlite")):
            if TOKEN.fullmatch(path.stem):
                yield path, read_manifest(path)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = VIEWER_SERVER

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            return

    def log_message(self, *_):
        pass

    def respond(self, status, content, mime, cache="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def json(self, status, payload):
        self.respond(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def get_tile(self, archive_id, revision, asset, coords):
        atmosphere = archive_id == "andarax" and re.fullmatch(r"fog-a2-[a-z0-9-]{1,72}(?:\.[0-9]{1,8})?-[0-9]{8}-[0-9]{8}-[a-f0-9]{1,3}-[0-9]{1,2}", asset)
        if not (TOKEN.fullmatch(asset) or atmosphere) or not TOKEN.fullmatch(revision):
            self.json(404, {"error": "Unknown map asset."})
            return
        zoom, x, y = [int(value) for value in coords]
        if not 0 <= zoom <= 22 or not all(0 <= point < 2**zoom for point in (x, y)):
            self.json(404, {"error": "Tile outside the grid."})
            return
        filename = archive_id + ".sqlite"
        if archive_id == "andarax":
            if asset.startswith("base-"):
                import regional_base
                try:
                    tile = regional_base.tile(self.server.archives, asset, zoom, x, y, revision)
                except ValueError as error:
                    self.json(404, {"error": str(error)})
                    return
                mime, image = tile or ("image/png", TRANSPARENT)
                self.respond(200, image, mime, CACHE_TILES if revision.startswith("mb-") else "no-store")
                return
            if asset.startswith("site-aerial-"):
                import site_aerial
                try:
                    image = site_aerial.tile(self.server.archives, asset, zoom, x, y)
                except (ValueError, OSError):
                    self.json(404, {"error": "Could not read the saved aerial photograph."})
                    return
                self.respond(200, image or TRANSPARENT, "image/png", CACHE_TILES if image else "no-store")
                return
            if asset.startswith("fog-"):
                import fog
                try:
                    image = fog.tile(self.server.archives, asset, zoom, x, y)
                except (ValueError, OSError, ImportError) as error:
                    self.json(404, {"error": str(error)})
                    return
                self.respond(200, image or TRANSPARENT, "image/png", CACHE_TILES)
                return
            if asset.startswith("rg-"):
                try:
                    image = regional_runtime.tile(self.server.archives, revision, asset, zoom, x, y)
                except ValueError as error:
                    self.json(404, {"error": str(error)})
                    return
                self.respond(200, image or TRANSPARENT, "image/png", CACHE_TILES)
                return
            if asset.startswith(("regional-tree-", "eco-regional-tree-")):
                from regional_structure import asset_archive
                filename = asset_archive(asset)
                if not filename:
                    self.json(404, {"error": "Unknown regional tree map."})
                    return
            elif analysis := eco_api.asset_archive(asset):
                filename = analysis
            elif asset.startswith(EXTRA_PREFIX):
                filename = EXTRA_ARCHIVE
            elif source := source_for_asset(asset):
                filename = series_archive(source)
            elif asset.startswith(MTN25_PREFIX):
                filename = MTN25_ARCHIVE
            elif comparison := comparison_archive(asset):
                filename = comparison
            elif wildfire := fire_archive_for_asset(asset):
                filename, _ = wildfire
        path = self.server.archives / filename
        if not path.is_file():
            self.json(404, {"error": "The map archive is unavailable."})
            return
        with closing(readonly(path)) as connection:
            row = connection.execute(
                "SELECT mime,data FROM tiles WHERE asset=? AND z=? AND x=? AND y=?", (asset, zoom, x, y),
            ).fetchone()
            if row is None and not connection.execute("SELECT 1 FROM assets WHERE id=?", (asset,)).fetchone():
                self.json(404, {"error": "The map asset is unavailable."})
                return
        mime, tile = row if row else ("image/png", TRANSPARENT)
        self.respond(200, tile, mime, CACHE_TILES)

    def values(self, path, layer_id, asset=None):
        manifest = read_manifest(path)
        layers = (manifest.get("regionalTree", {}).get("layers", []) if asset and asset.startswith("eco-wide")
                  else manifest["layers"])
        entry = next((item for item in layers if item["id"] == layer_id), None)
        value = entry.get("values") if entry else None
        if asset and entry:
            observation = next((item for item in entry["frames"] if item["asset"] == asset), None)
            if observation:
                value = observation.get("values") or value
            else:
                value = None
        if not value:
            self.json(404, {"error": "No analytical data for this map selection."})
            return
        folder = path.parent if path.is_relative_to(self.server.archives / "regional") else self.server.archives
        source = (folder / value["path"]).resolve()
        allowed = (folder / "values").resolve()
        if not source.is_relative_to(allowed) or source.suffix not in (".tif", ".gpkg", ".csv") or not source.is_file():
            self.json(404, {"error": "Analysis file is missing. Prepare the archive again."})
            return
        self.download(source)

    def download(self, source):
        with source.open("rb") as file:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{source.name}"')
            self.send_header("Content-Length", str(fstat(file.fileno()).st_size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command == "GET":
                shutil.copyfileobj(file, self.wfile, length=1024**2)

    def route(self):
        host = self.headers.get("Host", "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self.json(403, {"error": "Open the viewer on this computer."})
            return
        url = urlsplit(self.path)
        path = unquote(url.path)
        if path == "/api/eco/terrain.bin":
            from regional_terrain import surface_directory
            directory = surface_directory(self.server.archives, url.query)
            meta = read_record(directory / "terrain.json")
            source = directory / "terrain.bin"
            if (source.is_file() and source.stat().st_size == meta.get("bytes")
                    and url.query == "v=" + meta.get("revision", "")):
                self.respond(200, source.read_bytes(), "application/octet-stream", CACHE_TILES)
            else:
                self.json(404, {"error": "Terrain grid changed or missing. Reload the map."})
            return
        if path == "/api/eco/status":
            self.json(200, {**eco_api.status(self.server.archives), "token": self.server.import_token})
            return
        if path == "/api/eco/samples":
            self.json(200, eco_api.samples(self.server.archives))
            return
        if path == "/api/eco/analysis-results":
            from analysis_results import catalogue
            self.json(200, catalogue(self.server.archives))
            return
        if path.startswith("/api/eco/sample/"):
            try:
                self.respond(200, eco_api.photo(self.server.archives, path.split("/")[-1]), "image/jpeg")
            except (OSError, ValueError, PreparationBusy, TimeoutError) as error:
                self.json(404, {"error": str(error)})
            return
        if path == TERRAIN_ENDPOINT:
            self.json(200, {**terrain_status(self.server.archives), "token": self.server.import_token})
            return
        if path == CAMERAS_ENDPOINT:
            self.json(200, {"positions": read_positions(self.server.archives), "token": self.server.import_token})
            return
        if path == OSM_SETTINGS_ENDPOINT:
            self.json(200, {"settings": read_osm_settings(self.server.archives), "token": self.server.import_token})
            return
        if path == WILDFIRE_LABELS_ENDPOINT:
            self.json(200, {"positions": read_labels(self.server.archives), "token": self.server.import_token})
            return
        if match := TERRAIN_TILE.fullmatch(path):
            tile = terrain_tile(self.server.archives, match)
            if tile is None:
                # MapLibre treats a 404 as an intentional gap. Elevation gaps
                # must instead trigger the viewer's 2D fallback.
                self.json(503 if match[1] == "dem" else 404, {"error": "Terrain tile unavailable. Check the terrain archive."})
            else:
                content, mime = tile
                self.respond(200 if content else 204, content, mime, CACHE_TILES)
            return
        if path == NOTES_ENDPOINT:
            self.json(200, {"notes": read_notes(self.server.archives), "token": self.server.import_token,
                            "probeBatch": True, "regionVisibility": True})
            return
        if path == STUDY_AREA_ENDPOINT:
            self.json(200, {**read_preview(self.server.archives), "token": self.server.import_token})
            return
        if path == "/api/eco/base-status":
            import regional_base
            self.json(200, regional_base.status(self.server.archives))
            return
        if path.startswith("/api/eco/lidar/"):
            import lidar_local
            try:
                content, mime = lidar_local.asset(self.server.archives, path)
            except (OSError, ValueError):
                self.json(404, {"error": "Local terrain result unavailable."})
                return
            self.respond(200, content, mime)
            return
        if path.startswith("/api/eco/fog-local/"):
            import fog_local
            try:
                content, mime = fog_local.asset(self.server.archives, path)
            except (OSError, ValueError):
                self.json(404, {"error": "Local fog result unavailable."})
                return
            self.respond(200, content, mime)
            return
        if path == "/api/eco/fog-status":
            import fog
            self.json(200, fog.status(self.server.archives))
            return
        if path == "/api/eco/regional-status":
            self.json(200, regional_jobs.activity(self.server.archives))
            return
        if path == "/api/eco/dynamics-status":
            from regional_dynamics import read_status
            self.json(200, read_status(self.server.archives))
            return
        if path == "/api/eco/dynamics-layers":
            from regional_vegetation import refresh
            self.json(200, refresh(self.server.archives))
            return
        if area := IMPORT_ENDPOINTS.get(path):
            self.json(200, {**import_status(self.server.archives, area=area), "token": self.server.import_token})
            return
        if path == "/api/archives":
            self.json(200, self.server.catalog())
            return
        if path == "/favicon.ico":
            self.respond(204, b"", "image/x-icon")
            return
        if path.startswith("/api/archives/"):
            _, _, _, archive_id, *tail = path.split("/")
            if TOKEN.fullmatch(archive_id):
                archive_path = self.server.archives / (archive_id + ".sqlite")
                if archive_path.is_file():
                    if not tail:
                        manifest = read_manifest(archive_path)
                        if archive_id == "andarax":
                            manifest = add_andarax_products(self.server.archives, manifest)
                            if manifest.get("regional", {}).get("ids"):
                                import fog
                                manifest["fog"] = fog.status(self.server.archives)
                        self.json(200, manifest)
                        return
                    if archive_id == "andarax" and tail == ["wildfires"]:
                        self.json(200, regional_wildfires(self.server.archives, read_manifest(archive_path)))
                        return
                    if archive_id == "andarax" and len(tail) == 1 and tail[0] in LANDSAT_FILES:
                        source = self.server.archives / REPORT_DIR / tail[0]
                        if source.is_file():
                            self.download(source)
                            return
                    if archive_id == "andarax" and len(tail) == 2 and tail[0] == "validation":
                        if tail[1] == "ndvi-history":
                            history = fire_product(self.server.archives, FIRE_HISTORY, read_manifest(archive_path))
                            if history:
                                self.json(200, history["overlap"])
                                return
                        source = source_for_layer(tail[1])
                        series = ready_series(self.server.archives, source, read_manifest(archive_path)) if source else {}
                        if series:
                            report = self.server.archives / SERIES_REPORTS / report_name(source, series["revision"])
                            if report.is_file():
                                self.download(report)
                                return
                        self.json(404, {"error": "The NDVI validation report is unavailable."})
                        return
                    if len(tail) in (2, 3) and tail[0] == "values" and all(TOKEN.fullmatch(token) for token in tail[1:]):
                        if archive_id == "andarax" and len(tail) == 3 and tail[2].startswith("base-"):
                            from regional_base import source_for, product_for
                            if product_for(tail[2]):
                                path = source_for(self.server.archives, tail[2])
                                if path.is_file():
                                    self.values(path, tail[1], None if product_for(tail[2]) in ("pti","era5") else tail[2])
                                    return
                            self.json(404, {"error": "Regional map unavailable."})
                            return
                        if archive_id == "andarax" and tail[1].startswith("regional-tree-"):
                            from regional_structure import asset_archive
                            filename = asset_archive(tail[1])
                            if not filename or not (self.server.archives / filename).is_file():
                                self.json(404, {"error": "Unknown regional tree map."})
                                return
                            self.values(self.server.archives / filename, *tail[1:])
                            return
                        if archive_id == "andarax" and len(tail) == 3 and tail[1] == "wildfire-ndvi" and (comparison := comparison_archive(tail[2])):
                            self.values(self.server.archives / comparison, tail[1], tail[2])
                            return
                        if archive_id == "andarax" and len(tail) == 3 and (wildfire := fire_archive_for_asset(tail[2])):
                            filename, layer = wildfire
                            if not fire_product(self.server.archives, filename, read_manifest(archive_path)):
                                self.json(404, {"error": "The historical NDVI analysis data is unavailable."})
                                return
                            self.values(self.server.archives / filename, layer, tail[2])
                            return
                        if archive_id == "andarax" and len(tail) == 3 and tail[1] == "ndvi" and tail[2].startswith(EXTRA_PREFIX):
                            archive_path = self.server.archives / EXTRA_ARCHIVE
                            if not archive_path.is_file():
                                self.json(404, {"error": "Supplemental NDVI has not been prepared yet."})
                                return
                        elif archive_id == "andarax" and tail[1] in eco_api.LAYER_DB:
                            archive_path = self.server.archives / (eco_api.PRODUCTS["trees"]
                                if len(tail) == 3 and tail[2].startswith("eco-wide") else eco_api.LAYER_DB[tail[1]])
                            if not archive_path.is_file():
                                self.json(404, {"error": "Analysis unavailable."})
                                return
                        elif archive_id == "andarax" and (source := source_for_layer(tail[1])):
                            series = ready_series(self.server.archives, source, read_manifest(archive_path))
                            if not series:
                                self.json(404, {"error": "The NDVI series has not been prepared for this area."})
                                return
                            archive_path = self.server.archives / series_archive(source)
                        self.values(archive_path, *tail[1:])
                        return
                    if len(tail) == 6 and tail[0] == "tiles" and all(c.isascii() and c.isdecimal() and len(c) <= 8 for c in tail[3:]):
                        self.get_tile(archive_id, tail[1], tail[2], tail[3:])
                        return
            self.json(404, {"error": "Map archive or route not found."})
            return
        relative = "index.html" if path == "/" else path.lstrip("/")
        candidate = (self.server.build / relative).resolve()
        if not candidate.is_relative_to(self.server.build) or not candidate.is_file():
            self.json(404, {"error": "Viewer resource not found."})
            return
        mime = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
        cache = CACHE_TILES if relative.startswith("assets/") else "no-cache"
        self.respond(200, candidate.read_bytes(), mime, cache)

    def do_GET(self):
        try:
            self.route()
        except ConnectionError:
            return
        except (OSError, sqlite3.Error, ValueError, KeyError) as error:
            self.json(500, {"error": f"Cannot read the map archive. {error}"})

    do_HEAD = do_GET

    def update_saved_item(self, length, label, key, store):
        if not length or self.headers.get_content_type() != "application/json":
            self.close_connection = True
            self.json(400, {"error": f"Provide the {label} as JSON."})
            return
        try:
            changed = json.loads(self.rfile.read(length))
            result = store(self.server.archives, changed)
            self.json(200, result if key is None else {key: result, "token": self.server.import_token})
        except ConnectionError:
            return
        except (UnicodeError, ValueError) as error:
            self.json(400, {"error": str(error)})
        except PreparationBusy:
            self.json(409, {"error": f"{label.capitalize()}s are being saved in another window. Try again."})
        except (NoteConflict, CameraConflict) as error:
            self.json(409, {"error": str(error)})
        except (OSError, KeyError) as error:
            self.json(500, {"error": f"Cannot save the {label}s. {error}"})

    def analysis(self, action, body):
        root = self.server.archives
        if action == "base-start":
            import regional_base
            return regional_base.start(root, body)
        if action in ("site-aerial-plan", "site-aerial-start", "site-aerial-status"):
            import site_aerial
            return site_aerial.request(root, action, body)
        if action.startswith("cnig-"):
            import cnig
            if body:
                raise ValueError("Sign in on the CNIG website. The viewer accepts no account details.")
            return cnig.request(action)
        if action.startswith("lidar-"):
            import lidar_local
            return lidar_local.request(root, action, body)
        if action.startswith("fog-local-"):
            import fog_local
            return fog_local.request(root, action, body)
        if action in ("fog-plan", "fog-build", "fog-cancel"):
            import fog_jobs
            return fog_jobs.request(root, action, body)
        if action in ("atmosphere-profile", "fog-timeline"):
            return eco_api.worker(root, action, body)
        if action in ("fog-start", "fog-profile", "fog-ecology"):
            import fog
            return fog.start(root) if action == "fog-start" else fog.profile(root, body, action == "fog-ecology")
        if action in ("tree-preview", "history-preview"):
            from eco_tree_preview import preview
            return preview(root, body, historical=action == "history-preview")
        if action == "regional-plan":
            return regional_jobs.plan(root, body)
        if action == "regional-start":
            return regional_jobs.start(root, body)
        if action in ("regional-history", "daily-rain") and "municipalities" in body:
            return regional_runtime.history(root, body, action == "daily-rain")
        return eco_api.post(root, action, body)

    def do_POST(self):
        saved_item = SAVED_ITEMS.get(self.path)
        preferences = self.path in PREFERENCES_ENDPOINTS
        extra_ndvi = self.path == EXTRA_NDVI_ENDPOINT
        wildfires = self.path == WILDFIRE_ENDPOINT
        area = PREFERENCES_ENDPOINTS.get(self.path) if preferences else IMPORT_ENDPOINTS.get(self.path)
        series_source = SERIES_ENDPOINTS.get(self.path)
        terrain = next((action for action in TERRAIN_ACTIONS if self.path == TERRAIN_ENDPOINT + "/" + action), None)
        analysis = self.path in {"/api/eco/" + a for a in (
            "preview", "tree-preview", "history-preview", "tree-canopy-resume", "start", "label", "inspect",
            "daily-rain", "rain-events", "pixels", "surface", "fog-start", "fog-profile", "fog-ecology", "fog-timeline", "atmosphere-profile", "base-start",
            "site-aerial-plan", "site-aerial-start", "site-aerial-status",
            "cnig-status", "cnig-connect", "cnig-cancel", "cnig-disconnect",
            "lidar-plan", "lidar-start", "lidar-cancel", "lidar-status", "lidar-review", "lidar-reviews",
            "fog-local-plan", "fog-local-start", "fog-local-status", "fog-local-cancel",
            "fog-plan", "fog-build", "fog-cancel", "regional-plan", "regional-start", "regional-history", "terrain-analysis")}
        if not (area or saved_item or extra_ndvi or series_source or wildfires or terrain or analysis):
            self.close_connection = True
            self.json(404, {"error": "Unknown import endpoint."})
            return
        host = self.headers.get("Host", "")
        local_hosts = {f"{address}:{self.server.server_port}" for address in ("127.0.0.1", "localhost")}
        token = self.headers.get("X-Map-Import-Token", "").encode()
        if (host not in local_hosts or self.headers.get("Origin") != "http://" + host
                or not secrets.compare_digest(token, self.server.import_token.encode())):
            self.close_connection = True
            action = f"Save {saved_item[0]}s" if saved_item else "Start the import"
            self.json(403, {"error": f"{action} from the local viewer."})
            return
        length = self.headers.get("Content-Length", "0")
        limit = 1_000_000 if analysis or self.path == STUDY_AREA_ENDPOINT else 64_000 if saved_item else 2048
        if (self.headers.get("Transfer-Encoding") or not length.isascii() or not length.isdecimal()
                or len(length) > len(str(limit)) or int(length) > limit):
            self.close_connection = True
            reason = f"{saved_item[0]} size" if saved_item else "map import options"
            self.json(400, {"error": f"Invalid {reason}."})
            return
        if analysis:
            try:
                body = json.loads(self.rfile.read(int(length)))
                action = self.path.split("/")[-1]
                if not isinstance(body, dict):
                    raise ValueError("Provide a map analysis request.")
                if action in analysis_progress.READS and self.headers.get("Accept") == "application/x-ndjson":
                    return analysis_progress.stream(self, lambda: self.analysis(action, body))
                self.json(200, self.analysis(action, body))
            except ConnectionError:
                return
            except (ValueError, KeyError, TypeError) as error:
                self.json(400, {"error": str(error)})
            except PreparationBusy as error:
                self.json(409, {"error": str(error)})
            except (OSError, sqlite3.Error) as error:
                self.json(500, {"error": str(error)})
            return
        if saved_item:
            self.update_saved_item(int(length), *saved_item)
            return
        products = None
        if int(length):
            if extra_ndvi or series_source or wildfires or terrain:
                self.close_connection = True
                self.json(400, {"error": "This action uses the approved Andarax area."})
                return
            if self.headers.get_content_type() != "application/json":
                self.close_connection = True
                self.json(400, {"error": "Map import options must be JSON."})
                return
            try:
                payload = json.loads(self.rfile.read(int(length)))
                if not isinstance(payload, dict) or set(payload) != {"products"} or payload["products"] is None:
                    raise ValueError("Select map layers to import.")
                products = products_for(area, payload["products"], allow_empty=preferences)
            except (UnicodeError, ValueError) as error:
                self.json(400, {"error": str(error)})
                return
        elif preferences:
            self.json(400, {"error": "Provide the map layer selection."})
            return
        try:
            if terrain:
                result = terrain_control(self.server.archives, terrain)
            elif extra_ndvi:
                result = {"extraNdvi": start_extra_ndvi(self.server.archives)}
            elif wildfires:
                result = {"wildfires": start_wildfires(self.server.archives)}
            elif series_source:
                result = {"ndviSeries": start_series(self.server.archives, series_source)}
            elif preferences:
                result = {"preferredProducts": save_product_preferences(self.server.archives, products, area=area)}
            else:
                result = start_import(self.server.archives, products, area=area)
            self.json(200, {**result, "token": self.server.import_token})
        except ConnectionError:
            return
        except PreparationBusy as error:
            self.json(409, {"error": str(error)})
        except (OSError, sqlite3.Error, ValueError, KeyError) as error:
            self.json(500, {"error": f"Cannot start the import. {error}"})


def open_server(port, archives, build, open_browser):
    ports = tuple(range(port, port + 6)) if open_browser and port == VIEWER_PORT else (port,)
    for candidate in ports:
        try:
            return MapServer(candidate, archives, build)
        except OSError as error:
            port_in_use = error.errno in (errno.EADDRINUSE, 10048) or getattr(error, "winerror", None) in (10013, 10048)
            if port_in_use and candidate != ports[-1]:
                continue
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--port", type=int, default=VIEWER_PORT)
    parser.add_argument("--open", action="store_true", help="Open the viewer in the default browser")
    args = parser.parse_args()
    build = (ROOT / "dist").resolve()
    if not (build / "index.html").is_file():
        parser.exit(1, "The viewer build is missing. Run npm ci and npm run build in alggrroba_map_viewer.\n")
    archives = (args.data_dir or data_directory()).resolve()
    archives.mkdir(parents=True, exist_ok=True)
    with open_server(args.port, archives, build, args.open) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Algarroba map viewer is ready at {url}", flush=True)
        stop = Event()
        # A normal desktop session follows published NDVI even if another
        # process owns the import. Leave isolated test/inspection ports read-only.
        if args.open or (not args.data_dir and args.port == VIEWER_PORT):
            from regional_dynamics import watch
            Thread(target=watch, args=(archives, stop), daemon=True, name="vegetation").start()
        if args.open:
            print("Close this window or press Ctrl+C to stop the viewer.", flush=True)
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


if __name__ == "__main__":
    main()
