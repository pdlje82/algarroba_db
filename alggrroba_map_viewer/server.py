"""Serve the built viewer and offline map archive from this machine only."""

import argparse
import base64
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import shutil
from pathlib import Path
import sqlite3
from urllib.parse import unquote, urlsplit
import webbrowser

from archive import TOKEN, data_directory, read_manifest, readonly

ROOT = Path(__file__).resolve().parent
TRANSPARENT = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAQAAAAEACAYAAABccqhmAAABFUlEQVR4nO3BMQEAAADCoPVP7WsI'
    'oAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA6AwBPAABo9vSmwAAAABJRU5ErkJggg=='
)
CACHE_TILES = "public, max-age=31536000, immutable"


class MapServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, archives, build):
        self.archives = archives
        self.build = build
        super().__init__(("127.0.0.1", port), Handler)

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
        if self.command == "GET":
            self.wfile.write(content)

    def json(self, status, payload):
        self.respond(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def get_tile(self, archive_id, revision, asset, coords):
        if not TOKEN.fullmatch(asset) or not TOKEN.fullmatch(revision):
            self.json(404, {"error": "Unknown map asset."})
            return
        zoom, x, y = [int(value) for value in coords]
        if not 0 <= zoom <= 22 or not all(0 <= point < 2**zoom for point in (x, y)):
            self.json(404, {"error": "Tile outside the grid."})
            return
        path = self.server.archives / (archive_id + ".sqlite")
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
        self.respond(200, row[1] if row else TRANSPARENT, row[0] if row else "image/png", CACHE_TILES)

    def values(self, path, layer_id, asset=None):
        manifest = read_manifest(path)
        entry = next((item for item in manifest["layers"] if item["id"] == layer_id), None)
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
        source = (self.server.archives / value["path"]).resolve()
        allowed = (self.server.archives / "values").resolve()
        if not source.is_relative_to(allowed) or source.suffix not in (".tif", ".gpkg", ".csv") or not source.is_file():
            self.json(404, {"error": "Analysis file is missing. Prepare the archive again."})
            return
        size = source.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{source.name}"')
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "GET":
            with source.open("rb") as file:
                shutil.copyfileobj(file, self.wfile, length=1024**2)

    def route(self):
        host = self.headers.get("Host", "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self.json(403, {"error": "Open the viewer on this computer."})
            return
        path = unquote(urlsplit(self.path).path)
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
                        self.json(200, read_manifest(archive_path))
                        return
                    if len(tail) in (2, 3) and tail[0] == "values" and all(TOKEN.fullmatch(token) for token in tail[1:]):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--open", action="store_true", help="Open the viewer in the default browser")
    args = parser.parse_args()
    build = (ROOT / "dist").resolve()
    if not (build / "index.html").is_file():
        parser.exit(1, "The viewer build is missing. Run npm ci and npm run build in alggrroba_map_viewer.\n")
    args.data_dir.mkdir(parents=True, exist_ok=True)
    with MapServer(args.port, args.data_dir.resolve(), build) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Algarroba map viewer is ready at {url}", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
