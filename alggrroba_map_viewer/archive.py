"""SQLite format shared by the map preparation commands and the offline server."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time

SCHEMA_VERSION = 1
TOKEN = re.compile(r"[a-z0-9][a-z0-9_-]{0,95}", re.ASCII)
MAP_NOTES = "map-notes.geojson"
CAMERA_FILE = "andarax-camera-positions.json"
OSM_SETTINGS = "andarax-osm-settings.json"
STUDY_AREA = "study-area-preview.json"
WILDFIRE_LABELS = "andarax-wildfire-labels.json"


class PreparationBusy(RuntimeError):
    pass


def profile_directory():
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "Algarroba" / "MapViewer" if local else Path.home() / ".algarroba-map-viewer"


def location_setting():
    return profile_directory().with_name("map-viewer-location.txt")


def data_directory():
    setting = location_setting()
    if not setting.is_file():
        return profile_directory()
    path = Path(setting.read_text(encoding="utf-8").strip())
    if not path.is_absolute() or not path.is_dir():
        raise ValueError(f"The map directory in {setting} is unavailable: {path}.")
    return path


def checksum(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def read_record(path):
    # Windows can briefly deny a poll while a worker replaces progress.json.
    # Match the bounded retry in write_record. Never treat a lock as no job.
    for attempt in range(3):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(.04)


def write_record(path, payload):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload), encoding="utf-8")
    for attempt in range(3):
        try:
            pending.replace(path)
            return
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(.04)


def relocate_archive(source, target):
    """Copy the published archives and select their new location after verification."""
    source, target = source.resolve(), target.resolve()
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("Choose a separate map data directory.")
    if target.exists() and any(target.iterdir()):
        raise ValueError(f"The target map directory is not empty: {target}.")
    archives = sorted(source.glob("*.sqlite"))
    if not archives:
        raise ValueError(f"No published map archives in {source}.")
    with ExitStack() as locks:
        for archive in archives:
            locks.enter_context(preparation_lock(archive))
        if list(source.glob("*.partial")):
            raise ValueError(f"Complete the pending preparation in {source} before relocating it.")
        files = list(archives)
        for filename in (MAP_NOTES, CAMERA_FILE, WILDFIRE_LABELS, OSM_SETTINGS, STUDY_AREA):
            saved = source / filename
            locks.enter_context(preparation_lock(saved))
            if saved.is_file():
                files.append(saved)
        settings = source / "map-viewer-settings.json"
        if settings.is_file():
            files.append(settings)
        for subdir in ("sources", "values", "regional"):
            files.extend(path for path in (source / subdir).rglob("*") if path.is_file())
        if any(not path.resolve().is_relative_to(source) for path in files):
            raise ValueError("A source file resolves outside the map data directory.")
        target.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(target).free < sum(path.stat().st_size for path in files):
            raise ValueError(f"There is insufficient free space in {target}.")
        for path in files:
            copy = target / path.relative_to(source)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
            if checksum(path) != checksum(copy):
                raise ValueError(f"Copy verification failed for {path.name}.")
        for path in archives:
            read_manifest(target / path.name)
        setting = location_setting()
        setting.parent.mkdir(parents=True, exist_ok=True)
        pending = setting.with_suffix(".tmp")
        pending.write_text(str(target) + "\n", encoding="utf-8")
        pending.replace(setting)
    return target


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


@contextmanager
def preparation_lock(target):
    """Prevent competing prep commands from sharing the staging archive."""
    with Path(target).with_suffix(".lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as error:
            raise PreparationBusy(f"Another preparation command is using {Path(target).name}.") from error
        try:
            yield
        finally:
            lock.seek(0)
            release()


def preparation_active(target):
    if not target.with_suffix(".lock").exists():
        return False
    try:
        with preparation_lock(target):
            return False
    except PreparationBusy:
        return True


def published_layers(manifest):
    """Include mainland tree maps stored alongside the original study grids."""
    yield from manifest["layers"]
    yield from manifest.get("regionalTree", {}).get("layers", [])


def read_manifest(path):
    with closing(readonly(path)) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            raise ValueError(f"{path.name} uses archive version {version}. Rebuild it with this viewer.")
        row = connection.execute("SELECT payload FROM manifest WHERE id = 1").fetchone()
        if row is None:
            raise ValueError(f"{path.name} has no published manifest.")
        manifest = json.loads(row[0])
    required = ("title", "bounds", "boundary", "layers", "base", "start", "end", "coverage", "revision")
    if manifest.get("version") != SCHEMA_VERSION or any(key not in manifest for key in required):
        raise ValueError(f"{path.name} has an incomplete manifest.")
    layer_ids = {layer["id"] for layer in manifest["layers"]}
    if len(layer_ids) != len(manifest["layers"]) or manifest["base"] not in layer_ids:
        raise ValueError(f"{path.name} has an invalid layer catalog.")
    return manifest


class ArchiveWriter:
    """A resumable staging file is published atomically once its manifest is complete."""

    def __init__(self, path, *, resume=False, append=False):
        self.target = Path(path).resolve()
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.append = append
        partial = self.target.with_suffix(".partial")
        self.staging = self.target if append else partial
        if partial.exists() and (append or not resume):
            raise FileExistsError(f"Staging archive exists at {partial}. Finish it with --resume before appending.")
        if append:
            read_manifest(self.target)
        self.db = sqlite3.connect(self.staging, timeout=30)
        self.db.execute("PRAGMA foreign_keys = ON")
        if append:
            self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA synchronous = NORMAL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS manifest(
                id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS assets(
                id TEXT PRIMARY KEY, spec TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tiles(
                asset TEXT NOT NULL REFERENCES assets(id),
                z INTEGER NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL,
                mime TEXT NOT NULL, data BLOB NOT NULL,
                PRIMARY KEY(asset,z,x,y)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS progress(
                job TEXT NOT NULL, key TEXT NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY(job,key)
            ) WITHOUT ROWID;
            """
        )
        self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self.db.commit()

    def asset(self, asset_id):
        row = self.db.execute("SELECT spec FROM assets WHERE id=?", (asset_id,)).fetchone()
        return json.loads(row[0]) if row else None

    @contextmanager
    def write_asset(self, asset_id, spec, *, allow_empty=False):
        if not TOKEN.fullmatch(asset_id):
            raise ValueError(f"Invalid asset ID {asset_id!r}.")
        with self.db:
            self.db.execute("INSERT INTO assets VALUES (?,?)", (asset_id, json.dumps(spec)))
            yield lambda records: self.db.executemany(
                "INSERT INTO tiles VALUES (?,?,?,?,?,?)",
                ((asset_id, *record) for record in records),
            )
            if not allow_empty and not self.db.execute("SELECT 1 FROM tiles WHERE asset=? LIMIT 1", (asset_id,)).fetchone():
                raise ValueError(f"{asset_id} rendered no visible tiles.")

    def checkpoint(self, job, key, result=None):
        if result is not None:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO progress VALUES (?,?,?)", (job, key, json.dumps(result)))
            return result
        row = self.db.execute("SELECT result FROM progress WHERE job=? AND key=?", (job, key)).fetchone()
        return json.loads(row[0]) if row else None

    def publish(self, manifest, *, verify=True):
        assets = {row[0] for row in self.db.execute("SELECT id FROM assets")}
        for layer in published_layers(manifest):
            for frame in layer["frames"]:
                if frame["asset"] not in assets:
                    raise ValueError(f"{layer['id']} refers to missing asset {frame['asset']}.")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO manifest VALUES (1,?)",
                (json.dumps({"version": SCHEMA_VERSION, **manifest}, ensure_ascii=False),),
            )
            if verify:
                validated = self.db.execute("PRAGMA quick_check").fetchone()[0]
                if validated != "ok":
                    raise ValueError(f"SQLite validation failed: {validated}")
        if not self.append:
            self.close()
            os.replace(self.staging, self.target)
        elif verify:
            from housekeeping import after_publish
            after_publish(self.db, self.target)

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
