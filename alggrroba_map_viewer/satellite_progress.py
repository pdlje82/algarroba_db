"""Measure transfer activity during the current satellite preparation window."""

from collections import deque
from datetime import datetime
import json
import os
from threading import Event, Lock, Thread
import time

from osgeo import gdal

from archive import TOKEN
from satellite_import import write_record

NETWORK_STATS = "CPL_VSIL_NETWORK_STATS_ENABLED"


def log_message(message):
    # A regional worker can outlive the viewer that was reading stdout.
    # Console diagnostics must never turn a valid catalogue into a failed batch.
    try:
        print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)
    except (OSError, ValueError):
        pass


class SatelliteProgress:
    def __init__(self, directory, *, area="al20"):
        run = os.environ.get("MAP_VIEWER_SATELLITE_RUN", "")
        self.path = directory / f"{area}-satellite-{run}.transfer.json" if TOKEN.fullmatch(run) else None
        self.lock = Lock()
        self.finished = Event()
        self.thread = None
        self.network_stats = getattr(gdal, "NetworkStatsGetAsSerializedJSON", None)
        self.previous_network_config = gdal.GetConfigOption(NETWORK_STATS)
        self.samples = deque()
        self.received = 0
        self.last_error = False
        self.details = {"label": "Preparing the regional map"}

    def __enter__(self):
        if self.path:
            if self.network_stats:
                gdal.SetConfigOption(NETWORK_STATS, "YES")
                gdal.NetworkStatsReset()
            self.save()
            self.thread = Thread(target=self.sample, daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *_):
        if self.thread:
            self.finished.set()
            self.thread.join()
            if self.network_stats:
                gdal.SetConfigOption(NETWORK_STATS, self.previous_network_config)
                gdal.NetworkStatsReset()

    def new_window(self, first, last):
        with self.lock:
            if self.path and self.network_stats:
                gdal.NetworkStatsReset()
            self.received = 0
            self.samples.clear()
            self.details = {"from": str(first), "through": str(last), "label": "Checking source imagery",
                            "receiving": True}

    def capture(self, captured, bands):
        with self.lock:
            self.details.update(capture=captured, bandsTotal=bands, bandsRead=0, bandsSkipped=0)

    def stage(self, label, *, receiving=False):
        with self.lock:
            self.details.update(label=label, receiving=receiving)
        log_message(label)

    def bytes_received(self, size):
        if self.path:
            with self.lock:
                self.received += size

    def band_read(self):
        with self.lock:
            self.details["bandsRead"] += 1

    def bands_skipped(self, count):
        with self.lock:
            self.details["bandsSkipped"] += count

    def snapshot(self):
        with self.lock:
            stats = json.loads(self.network_stats() or "{}") if self.network_stats else {}
            gdal_bytes = sum(item.get("downloaded_bytes", 0) for item in stats.get("methods", {}).values())
            received = self.received + gdal_bytes
            now = time.monotonic()
            self.samples.append((now, received))
            while len(self.samples) > 1 and self.samples[1][0] <= now - 5:
                self.samples.popleft()
            earlier, before = self.samples[0]
            rate = max(0, round((received - before) / (now - earlier))) if now - earlier >= 1 else None
            return {**self.details, "bytesReceived": received if self.network_stats else None,
                    "bytesPerSecond": rate if self.network_stats and self.details.get("receiving") else None,
                    "updatedAt": time.time()}

    def save(self):
        try:
            write_record(self.path, self.snapshot())
            self.last_error = False
        except (OSError, RuntimeError, ValueError) as error:
            if not self.last_error:
                log_message(f"Transfer statistics unavailable. {error}")
                self.last_error = True

    def sample(self):
        while not self.finished.wait(1):
            self.save()
