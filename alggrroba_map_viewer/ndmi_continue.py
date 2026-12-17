"""Extend the saved NDMI timeline, one calendar year at a time.

Preview by default. --run waits for an existing moisture import and uses the
viewer's normal storage limits and job locks. --stop prevents another batch
from starting without interrupting the current worker. Remove the hold file
explicitly before running the queue again.
"""

import argparse
from collections import defaultdict
from datetime import date
from pathlib import Path
import sqlite3
import time

from archive import PreparationBusy, data_directory, preparation_lock, read_manifest
from ndvi_series import START
import regional_detail
import regional_jobs as jobs
from regional_runtime import APPROVED, ITEMS, _satellite_index

QUEUE = jobs.FOLDER / "ndmi-continue"
HOLD = QUEUE.with_suffix(".hold")


def pending(root, first, through):
    """Use the viewer's checked dates, including cloudy days and multi-block towns."""
    if not START <= first <= through <= date.today():
        raise ValueError("Choose dates between January 2017 and today.")
    if set(jobs.active(root)) != set(APPROVED):
        raise ValueError("The study area changed. Select all approved municipalities to continue.")
    layers = read_manifest(root / "andarax.sqlite")["layers"]
    source = next((row for row in layers if row["id"] == "ndmi"), {})
    days = sorted({f["captured"] for f in source.get("frames", [])
                   if str(first) <= f["captured"] <= str(through)})
    if not days:
        raise ValueError("No saved moisture observations in this interval.")
    parts = defaultdict(list)
    for part in regional_detail.products(root, APPROVED):
        if part["source"] == "ndmi":
            parts[part["id"]].append(part)
    missing = defaultdict(list)
    for code in sorted(APPROVED):
        if ITEMS[code]["area"] <= ITEMS[code]["overlap"]:
            continue
        frames = [{"captured": day} for day in days]
        _satellite_index(parts[code], {"frames": frames}, {code}, "ndmi")
        for frame in frames:
            if not frame["regionalCoverage"]["checked"]:
                missing[frame["captured"]].append(code)

    # A checked date breaks the interval. A new date inserted in an old
    # timeline must not cause a refresh of the surrounding observations.
    result = []
    previous = None
    for day in days:
        ids = missing[day]
        if ids:
            if previous == (day[:4], ids):
                result[-1]["through"] = day
            else:
                result.append(dict(jobs=["ndmi"], ids=ids, first=day, through=day))
        previous = day[:4], ids
    return result


def wait_for_worker(root, request=None):
    """Only a successful release may advance the queue. Never restart a stopped job."""
    last_change = time.monotonic()
    previous = None
    while True:
        status = jobs.status(root, moisture=True)
        state = status["state"]
        if state == "idle" and request is None and not jobs._active(root, True):
            return
        if status.get("job") != "ndmi" or state not in ("running", "complete"):
            raise ValueError(f"Moisture import {state}. {status.get('detail', '')}")
        if request and any(request[k] != status.get(k) for k in ("first", "through", "ids")):
            raise ValueError("Another moisture request replaced this batch.")
        if state == "complete" and not jobs._active(root, True):
            return
        if status != previous:
            last_change = time.monotonic()
            previous = status
        elif time.monotonic() - last_change > 1800:
            raise ValueError("No moisture worker update for 30 minutes. Check the existing job.")
        if request is None:
            check_hold(root)
        time.sleep(15)


def check_hold(root):
    if (root / HOLD).exists():
        raise ValueError(f"Queue stopped. Remove {root / HOLD} before continuing.")


def describe(request):
    return f"{request['first']} to {request['through']} · {len(request['ids'])} municipalities"


def run(root, first, through):
    with preparation_lock(root / QUEUE):
        check_hold(root)
        print("Waiting for any current vegetation moisture import to finish.", flush=True)
        wait_for_worker(root)
        while True:
            check_hold(root)
            batches = pending(root, first, through)
            if not batches:
                print("All saved moisture dates checked.", flush=True)
                return
            request = batches[0]
            plan = jobs.plan(root, request)
            if plan["blocked"]:
                raise ValueError(plan["blocked"])
            if plan["jobs"] != ["ndmi"]:
                raise ValueError("Only a vegetation moisture job may be started.")
            print("Preparing NDMI", describe(request), flush=True)
            check_hold(root)
            jobs.start(root, {**request, "confirmed": ["ndmi"]})
            wait_for_worker(root, request)
            # Do not retry a successful-looking worker that published no checks.
            if pending(root, date.fromisoformat(request["first"]), date.fromisoformat(request["through"])):
                raise ValueError("Incomplete moisture coverage after publication. Review the saved blocks.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="Map archive (defaults to viewer settings)")
    parser.add_argument("--first", type=date.fromisoformat, default=START)
    parser.add_argument("--through", type=date.fromisoformat, default=date.today())
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--stop", action="store_true")
    args = parser.parse_args()
    try:
        root = (args.root or data_directory()).resolve()
        if args.stop:
            (root / HOLD).touch()
            print(f"Further moisture batches stopped. Hold file {root / HOLD}")
        elif args.run:
            run(root, args.first, args.through)
        else:
            batches = pending(root, args.first, args.through)
            print(f"Preview only. {len(batches)} NDMI batches currently unchecked.")
            for request in batches:
                print(describe(request))
    except (OSError, ValueError, PreparationBusy, sqlite3.Error) as error:
        parser.exit(1, f"NDMI queue stopped. {error}\n")


if __name__ == "__main__":
    main()
