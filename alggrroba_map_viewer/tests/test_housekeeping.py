"""Exercise automatic cleanup through real SQLite publications in a temporary archive."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, read_manifest
from housekeeping import _compact_if_needed, obsolete
from ndvi_series import MONTHLY_LAYER, REPORTS, report_name


class HousekeepingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.reports = self.root / REPORTS
        self.reports.mkdir(parents=True)
        self.target = self.root / "andarax.ndvi-monthly-fused.sqlite"
        self.original = self.publish(self.target, "1")

    def publish(self, target, digit, *, verify=True, broken=None):
        revision = digit * 16
        layer = MONTHLY_LAYER
        report = report_name("monthly", revision)
        if broken != "report":
            (self.reports / report).write_text('{"months":[{}]}')
        asset = f"{layer}-2017-01-01-{revision}"
        raster = self.root / "values" / target.stem / f"{asset}-{revision}.tif"
        raster.parent.mkdir(parents=True, exist_ok=True)
        if broken != "raster":
            raster.write_bytes(b"test")
        frame = {"asset": asset, "values": {"path": raster.relative_to(self.root).as_posix()}}
        views = {name: {"asset": asset + "-" + name} for name in ("observed", "evidence", "difference")}
        with ArchiveWriter(target, append=target.exists()) as writer:
            for spec in (frame, *views.values()):
                with writer.write_asset(spec["asset"], spec) as add:
                    add([(7, 62, 49, "image/png", b"test")])
            frame["monthlyViews"] = views
            if broken == "view":
                views.pop("evidence")
            writer.publish({
                "title": "test", "bounds": [], "boundary": {}, "base": layer, "coverage": [],
                "start": "2017-01-01", "end": "2017-01-31", "revision": revision,
                "monthlyRelease": not target.stem.endswith(".pilot"),
                "layers": [{"id": layer, "frames": [frame], "ndviSeries": {"report": report}}],
            }, verify=verify)
        return raster

    def test_append_prunes_superseded_tiles_rasters_and_reports_only(self):
        pilot = self.publish(self.root / "andarax.ndvi-monthly-fused.pilot.sqlite", "2")
        custom = self.original.with_name("ndvi-monthly-fused-my-study-1234567890abcdef.tif")
        custom.touch()
        foreign = self.reports / report_name("hls", "0" * 16)
        foreign.touch()
        current = self.publish(self.target, "3")
        self.assertFalse(self.original.exists())
        self.assertFalse((self.reports / report_name("monthly", "1" * 16)).exists())
        for path in (current, pilot, custom, foreign, self.reports / report_name("monthly", "2" * 16),
                     self.reports / report_name("monthly", "3" * 16)):
            self.assertTrue(path.is_file(), path)
        with closing(sqlite3.connect(self.target)) as db:
            self.assertEqual(obsolete(db, self.target), (set(), set()))
            for table in ("assets", "tiles"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 4)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_defers_for_incomplete_publications(self):
        self.publish(self.target, "2", verify=False)
        self.assertTrue(self.original.exists())
        for digit, failure in zip("345", ("report", "raster", "view")):
            self.publish(self.target, digit, broken=failure)
            self.assertTrue(self.original.exists())
            with closing(sqlite3.connect(self.target)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM assets").fetchone()[0], int(digit) * 4)

    def test_checkpoints_and_unrelated_archives_are_protected(self):
        first = read_manifest(self.target)["layers"][0]["frames"][0]
        with ArchiveWriter(self.target, append=True) as writer:
            writer.checkpoint("resume", "work", first)
        self.publish(self.target, "2")
        self.assertTrue(self.original.exists())
        with closing(sqlite3.connect(self.target)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM assets").fetchone()[0], 8)
            with self.assertRaises(ValueError):
                obsolete(db, self.root / "andarax.sqlite")

    def test_complete_comparisons_expire_only_outdated_wildfire_checkpoints(self):
        from housekeeping import _retire_fire_checkpoints

        with ArchiveWriter(self.target, append=True) as writer:
            for name in ("old", "new"):
                writer.checkpoint("wildfire-comparison", name, {"ok": True})
            writer.checkpoint("other", "old", {"ok": True})
            entry = {"checkpoint": "new", "complete": False}
            release = {"comparisons": {"fire": entry}}
            _retire_fire_checkpoints(writer.db, release)
            self.assertTrue(writer.checkpoint("wildfire-comparison", "old"))
            entry["complete"] = True
            _retire_fire_checkpoints(writer.db, release)
            self.assertIsNone(writer.checkpoint("wildfire-comparison", "old"))
            self.assertTrue(writer.checkpoint("wildfire-comparison", "new"))
            self.assertTrue(writer.checkpoint("other", "old"))

    def test_rain_period_refresh_removes_only_superseded_generated_files(self):
        target = self.root / "andarax.eco-rain.sqlite"
        folder = self.root / "values" / target.stem
        folder.mkdir(parents=True)
        other = folder / "eco-rain-custom-my-fields.tif"
        other.touch()
        generated = []
        for digit in ("a", "b"):
            asset = "eco-rain-custom-" + digit * 20
            path = folder / (asset + "-" + digit * 16 + ".tif")
            path.touch()
            generated.append(path)
            frame = {"asset": asset, "values": {"path": path.relative_to(self.root).as_posix()}}
            with ArchiveWriter(target, append=target.exists()) as writer:
                with writer.write_asset(asset, frame) as add:
                    add([(7, 62, 49, "image/png", b"test")])
                writer.publish({
                    "title": "Rainfall", "base": "eco-rain-custom", "bounds": [], "boundary": {},
                    "coverage": [], "start": "2010-01-01", "end": "2011-01-01", "revision": digit,
                    "layers": [{"id": "eco-rain-custom", "frames": [frame]}],
                })
        self.assertFalse(generated[0].exists())
        self.assertTrue(generated[1].exists())
        self.assertTrue(other.exists())

    def test_compaction_waits_for_free_space(self):
        from unittest.mock import MagicMock

        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (32768,)
        with patch("housekeeping.shutil.disk_usage") as space:
            space.return_value.free = 1
            _compact_if_needed(db, self.target)
            self.assertNotIn(("VACUUM",), [call.args for call in db.execute.call_args_list])
            space.return_value.free = 4 * 1024**3
            _compact_if_needed(db, self.target)
            db.execute.assert_any_call("VACUUM")

    def test_historical_tree_refresh_preserves_detailed_maps_and_raw_crops(self):
        from eco_api import PRODUCTS
        target = self.root / PRODUCTS["history"]
        detailed = self.root / PRODUCTS["trees"]
        raw = self.root / "regional/structure/historical/csic-canopy-2008.tif"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"canopy")
        detailed.write_bytes(b"10 m map")
        folder = self.root / "values" / target.stem
        folder.mkdir(parents=True)
        generated = []
        for digit in ("a", "b"):
            asset = "eco-history-score-2008-" + digit * 16
            path = folder / (asset + "-" + digit * 16 + ".tif")
            path.touch()
            generated.append(path)
            frame = {"asset": asset, "values": {"path": path.relative_to(self.root).as_posix()}}
            with ArchiveWriter(target, append=target.exists()) as writer:
                with writer.write_asset(asset, frame) as add:
                    add([(7, 62, 49, "image/png", b"test")])
                writer.publish({
                    "title": "Historical", "base": "eco-history-score", "bounds": [], "boundary": {},
                    "coverage": [], "start": "2008-01-01", "end": "2008-12-31", "revision": digit,
                    "layers": [{"id": "eco-history-score", "frames": [frame]}],
                })
        self.assertFalse(generated[0].exists())
        self.assertTrue(generated[1].exists())
        self.assertEqual(raw.read_bytes(), b"canopy")
        self.assertEqual(detailed.read_bytes(), b"10 m map")
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute("SELECT id FROM assets").fetchall(), [(asset,)])
