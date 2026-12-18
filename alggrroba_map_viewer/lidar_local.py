"""On-demand local terrain jobs. Only server-resolved saved polygons and known sheets."""
import base64
import io
from pathlib import Path
import re
import threading

from archive import preparation_active, preparation_lock, PreparationBusy, read_record, write_record
from map_notes import read_notes
import cnig

MODEL = "d8-faces-1"
BASE = Path("regional/lidar")
INDEX = "Informacion_Auxiliar_MDT50cm.zip"
CATALOGUE = "https://centrodedescargas.cnig.es/CentroDescargas/"
TILE = re.compile(r"MDT50CM-ETRS89-H30-[0-9]{4}-[1-8]-[1-8]-COB3-V[0-9]+\.tif", re.I)
KEY = re.compile(r"[a-f0-9]{24}")
ASSET = re.compile(r"/api/eco/lidar/([a-f0-9]{24})/(report\.json|candidates\.geojson|"
                   r"photo-[0-9]{1,8}\.jpg|(?:height|shade|slope|curvature|relief|depth|area|flow|flags)\.(?:tif|bin))")
GUARD = threading.Lock()


def resolve(root, region):
    note = next((f for f in read_notes(root)["features"]
                 if f["id"] == region and f["geometry"]["type"] == "Polygon"), None)
    if not note:
        raise ValueError("Choose a saved polygon in Probes & Regions.")
    return dict(region=region, name=note["properties"]["name"], geometry=note["geometry"])


def _job(base):
    job = read_record(base/"job.json")
    if job.get("state") == "running" and not any(preparation_active(base/lock) for lock in ("worker", "compute")):
        job = read_record(base/"job.json")
        if job.get("state") == "running":
            job.update(state="failed", error="Preparation interrupted. Run it again.")
    if job.get("state") in ("running", "failed"):
        # Older jobs kept the last sheet and retry stage only in progress.json.
        # Never attach the progress of a different study or replace its error.
        progress = read_record(base/"progress.json")
        if job["key"] == progress.get("key"):
            job.update({k: progress[k] for k in ("label", "step", "transfer") if k in progress})
    return job


def _launch(root, task):
    from eco_api import worker
    base = root/BASE
    started, errors = threading.Event(), []

    def supervise():
        try:
            with preparation_lock(base/"worker"):
                if preparation_active(base/"compute"):
                    raise PreparationBusy("A local terrain study is already running.")
                (base/"cancel").unlink(missing_ok=True)
                (base/"progress.json").unlink(missing_ok=True)
                job = dict(key=task["key"], region=task["region"], state="running", label="Opening terrain", step=0)
                write_record(base/"job.json", job)
                started.set()
                try:
                    build = task
                    if task.get("download"):
                        from lidar_download import prepare
                        build = prepare(root, task, worker)
                    result = worker(root, "lidar-build", build)
                    job.update(state="complete", step=7, label="Terrain study ready", resultKey=result["key"])
                except Exception as exc:
                    if (base/"cancel").exists():
                        job.update(state="cancelled", label="Calculation stopped. Saved surveys are unchanged.")
                    else:
                        job.update(state="failed", error=str(exc)[:512], needsAuth=isinstance(exc, cnig.SignInRequired))
                write_record(base/"job.json", job)
        except (OSError, PreparationBusy) as exc:
            errors.append(exc)
        finally:
            started.set()
    threading.Thread(target=supervise, daemon=True).start()
    started.wait()
    if errors:
        raise errors[0]


def request(root, action, body):
    from eco_api import worker
    base = root/BASE
    if action == "lidar-status":
        return _job(base)
    if action == "lidar-plan":
        result = worker(root, "lidar-plan", resolve(root, body.get("region")))
        saved = base/result["key"]/"report.json"
        previous = []
        for path in base.glob("*/report.json"):
            if path == saved or not KEY.fullmatch(path.parent.name):
                continue
            row = read_record(path)
            if row.get("region") == result["region"] and row.get("model") == MODEL:
                previous.append({k: row[k] for k in ("key", "created", "covered", "cells", "name")})
        return dict(plan=result, ready=saved.is_file(), job=_job(base),
                    previous=sorted(previous, key=lambda x: x["created"], reverse=True))
    key = body.get("key")
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError("Choose an existing terrain study.")
    with GUARD:
        if action == "lidar-cancel":
            job = _job(base)
            if job.get("key") == key and job.get("state") == "running":
                (base/"cancel").touch()
            return job
        if action == "lidar-start":
            task = resolve(root, body.get("region"))
            if type(body.get("covered")) is not int or type(body.get("download", False)) is not bool:
                raise ValueError("Check terrain coverage before running.")
            base.mkdir(parents=True, exist_ok=True)
            _launch(root, {**task, "key": key, "covered": body["covered"], "download": body.get("download", False)})
            return _job(base)
        folder = base/key
        if not (folder/"report.json").is_file():
            raise ValueError("Prepare local terrain first.")
        if action == "lidar-reviews":
            return read_record(folder/"reviews.json")
        if action == "lidar-review":
            i = body.get("i")
            label = body.get("label")
            note = body.get("note", "")
            if (type(i) is not int or label not in ("Unverified", "Wall", "Natural step", "Other structure", "Unclear")
                    or not isinstance(note, str) or len(note) > 500 or
                    not any(row["i"] == i for row in read_record(folder/"report.json")["hits"])):
                raise ValueError("Choose a mapped candidate, a classification and a short field note.")
            with preparation_lock(folder/"reviews"):
                entries = read_record(folder/"reviews.json")
                photo = body.get("photo")
                file = folder/("photo-" + str(i) + ".jpg")
                if photo:
                    from PIL import Image
                    try:
                        with Image.open(io.BytesIO(base64.b64decode(photo, validate=True))) as image:
                            if image.format != "JPEG" or max(image.size) > 1600:
                                raise ValueError()
                            tmp = file.with_suffix(".part")
                            image.convert("RGB").save(tmp, "JPEG", quality=90)
                            tmp.replace(file)
                    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
                        raise ValueError("Choose a smaller photograph.") from None
                entries[str(i)] = dict(label=label, note=note, photo=file.is_file())
                write_record(folder/"reviews.json", entries)
                return entries
    raise ValueError("Unknown terrain action.")


def asset(root, path):
    match = ASSET.fullmatch(path)
    if not match:
        raise ValueError("Unknown terrain product.")
    key, name = match.groups()
    folder = root/BASE/key
    if not (folder/"report.json").is_file():
        raise ValueError("Study not yet complete.")
    if name.endswith(".jpg"):
        return (folder/name).read_bytes(), "image/jpeg"
    if name.endswith(".bin"):
        from PIL import Image
        with Image.open(folder/(name[:-4]+".tif")) as image:
            if image.mode not in ("L", "F"):
                raise ValueError("Invalid local terrain raster.")
            return image.tobytes(), "application/octet-stream"
    mime = "image/tiff" if name.endswith(".tif") else "application/json"
    return (folder/name).read_bytes(), mime
