"""Run the real rainfall editor against an isolated, temporary copy of the rainfall archive."""
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading

VIEWER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VIEWER))
from archive import ArchiveWriter, data_directory, read_manifest, readonly
from eco_api import PRODUCTS
from server import MapServer


def fixture(source, target):
    base = read_manifest(source / "andarax.sqlite")
    base.update(defaultLayer="eco-rain-annual", subtitle="Rainfall browser fixture",
                layers=[{**item, "frames": []} for item in base["layers"] if item["id"] == base["base"]])
    with ArchiveWriter(target / "andarax.sqlite") as db:
        db.publish(base)
    rainfall = PRODUCTS["rain"]
    with closing(readonly(source / rainfall)) as original, closing(sqlite3.connect(target / rainfall)) as copy:
        original.backup(copy)
    for layer in read_manifest(target / rainfall)["layers"]:
        for frame in layer["frames"]:
            relative = Path(frame["values"]["path"])
            path = (source / relative).resolve()
            if (not path.is_relative_to((source / "values").resolve()) or path.suffix != ".tif"
                    or not (target / relative).resolve().is_relative_to(target.resolve())):
                raise ValueError("Invalid rainfall fixture path")
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target / relative)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="rain-viewer-") as directory:
        root = Path(directory)
        fixture(data_directory(), root)
        build = VIEWER / ("test-results/rain-dist" if "--isolated-build" in sys.argv else "dist")
        with MapServer(0, root, build) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(["node", "tests/rain-browser.mjs", "http://127.0.0.1:" + str(server.server_port)],
                               cwd=VIEWER, check=True, timeout=130)
            finally:
                server.shutdown()
                thread.join()
