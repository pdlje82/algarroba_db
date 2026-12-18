"""An independent, resumable preparation job for the Andarax 3D surface and surroundings."""

from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

from andarax_boundary import boundary_key
from archive import (PreparationBusy, preparation_active, preparation_lock, read_manifest, read_record,
                     readonly, write_record)

ENDPOINT = "/api/terrain/andarax"
ACTIONS = ("start", "resume", "pause", "refresh-osm", "repair")
ESTIMATE = 3 * 1024**3  # Includes the extract, GDAL scratch work and resumption checkpoints.
TILE_PATH = re.compile(ENDPOINT + r"/(dem|osm)/([0-9a-f]{20})-([0-9a-f]{16})/(\d{1,2})/(\d{1,8})/(\d{1,8})", re.ASCII)


class Paused(Exception):
    pass


def directory(root, key):
    return root / "sources" / "andarax" / "terrain" / key


def area(root):
    boundary = read_manifest(root / "andarax.sqlite")["boundary"]
    return boundary, directory(root, boundary_key(boundary))


def published(folder, kind):
    meta = read_record(folder / (kind + ".json"))
    if meta and (folder / f"{kind}-{meta['revision']}.sqlite").is_file():
        return meta
    return None


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def terrain_status(root):
    from regional_terrain import current, ROOT
    from regional_osm import current as current_osm
    _, folder = area(root)
    job = read_record(folder / "progress.json")
    dem, osm = published(folder, "dem"), published(folder, "osm")
    regional = current(root)
    if regional:
        dem = published(regional, "dem") or dem
    vectors = current_osm(root)
    if vectors:
        osm = published(vectors, "osm") or osm
    if job.get("state") == "running":
        if not preparation_active(folder / "worker") and time.time() - job.get("launched", 0) > 20:
            job.update(state="paused", stage="Preparation interrupted", detail="Resume from saved work.")
        elif (folder / "pause").exists():
            job["state"] = "pausing"
    if job.get("state") == "ready" and not (dem and osm):
        job.update(state="paused", stage="Missing terrain files", detail="Resume to recreate the missing archive.")
    return {"state": "idle", "estimatedBytes": ESTIMATE, "dem": dem, "osm": osm,
            "regionalAvailable": (root / ROOT.parent / "municipalities.geojson").is_file(), **job}


def control(root, action):
    if action not in ACTIONS:
        raise ValueError("Unknown terrain action.")
    _, folder = area(root)
    folder.mkdir(parents=True, exist_ok=True)
    with preparation_lock(folder / "launch"):
        status = terrain_status(root)
        active = status["state"] in ("running", "pausing")
        pause = folder / "pause"
        if action == "pause":
            if active:
                pause.touch()
            return terrain_status(root)
        if active or preparation_active(folder / "worker"):
            raise PreparationBusy("Terrain preparation is already running.")
        refresh = action == "refresh-osm" or (action == "resume" and status.get("refresh", False))
        repair = action == "repair" or (action == "resume" and status.get("repair", False))
        if status["dem"] and status["osm"] and status["osm"].get("studyOverlay") and not refresh and not repair:
            return status
        if os.name != "nt":
            raise ValueError("Use the QGIS preparation command to build terrain on this computer.")
        pause.unlink(missing_ok=True)
        progress = folder / "progress.json"
        job = dict(state="running", stage="Starting QGIS", launched=time.time(), updatedAt=now(), refresh=refresh, repair=repair)
        write_record(progress, job)
        try:
            cmd = os.environ.get("ComSpec", "C:/Windows/System32/cmd.exe")
            command = [cmd, "/d", "/c", "call", "OpenMapViewer.cmd", "terrain-3d"]
            if refresh:
                command.append("--refresh-osm")
            if repair:
                command.append("--repair")
            with (folder / "prepare.log").open("ab") as log:
                subprocess.Popen(command, cwd=Path(__file__).parent, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT,
                                 env={**os.environ, "MAP_VIEWER_DATA_DIR": str(root), "PYTHONUNBUFFERED": "1"},
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            write_record(progress, {**job, "state": "failed", "error": str(exc)})
            raise
    return terrain_status(root)


def publish(folder, kind, meta):
    path = folder / f"{kind}.sqlite"
    with closing(readonly(path)) as db:
        if not db.execute("SELECT 1 FROM tiles LIMIT 1").fetchone() or db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError(f"Cannot publish the incomplete {kind} tile archive.")
    revision = folder.name + "-" + uuid4().hex[:16]
    path.replace(folder / f"{kind}-{revision}.sqlite")
    write_record(folder / (kind + ".json"), {**meta, "revision": revision, "preparedAt": now(),
                 "tiles": [f"{ENDPOINT}/{kind}/{revision}/{{z}}/{{x}}/{{y}}"]})


def run_preparation(root, *, refresh=False, repair=False):
    boundary, folder = area(root)
    folder.mkdir(parents=True, exist_ok=True)
    with preparation_lock(folder / "worker"):
        progress = folder / "progress.json"
        pause = folder / "pause"
        if read_record(progress).get("state") != "running":
            pause.unlink(missing_ok=True)
        job = dict(state="running", refresh=refresh, repair=repair)
        last_write = 0

        def report(stage, done=0, total=0, detail=""):
            nonlocal last_write
            if pause.exists():
                raise Paused()
            current = time.monotonic()
            if stage != job.get("stage") or done == total or current - last_write >= .4:
                job.update(stage=stage, done=done, total=total, detail=detail, updatedAt=now())
                write_record(progress, job)
                last_write = current

        try:
            report("Checking saved terrain")
            if repair or not published(folder, "dem"):
                from terrain_dem import build_dem
                meta = build_dem(root, folder, boundary, report)
                report("Verifying terrain tiles")
                publish(folder, "dem", meta)
                job["repair"] = False
            # A ring-only archive remains available until its replacement
            # has been built and verified using the saved Andalucía extract.
            osm = published(folder, "osm")
            if refresh or not osm or not osm.get("studyOverlay"):
                report("Preparing OpenStreetMap overlay and surroundings")
                from terrain_osm import build_osm
                meta = build_osm(root, folder, boundary, report, refresh=refresh)
                report("Verifying OpenStreetMap tiles")
                publish(folder, "osm", meta)
            job.update(state="ready", stage="Ready offline", done=1, total=1, detail="", refresh=False)
        except Paused:
            job.update(state="paused", detail="Saved work will be reused on resume.")
        except Exception as exc:
            job.update(state="failed", error=str(exc) or type(exc).__name__)
            raise
        finally:
            write_record(progress, {**job, "updatedAt": now()})


def terrain_tile(root, match):
    from regional_terrain import ROOT
    kind, key, version, *xyz = match.groups()
    z, x, y = map(int, xyz)
    path = directory(root, key) / f"{kind}-{key}-{version}.sqlite"
    if not path.is_file():
        path = root / ROOT / key / path.name
    if z > 22 or max(x, y) >= 2**z or not path.is_file():
        return None
    with closing(readonly(path)) as db:
        row = db.execute("SELECT data FROM tiles WHERE z=? AND x=? AND y=?", (z, x, y)).fetchone()
    if kind == "osm":
        return (row[0] if row else b"", "application/vnd.mapbox-vector-tile")
    return (row[0], "image/png") if row else None
