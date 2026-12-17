"""Missing monthly files can be cached while a separate monthly publisher runs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from archive import preparation_lock, read_record, write_record
from eco_api import selection, preview
from eco_worker import prepare
from ndvi_series import archive_name
from regional_jobs import LOCK, STATUS, status
from regional_ndvi import FOLDER
from regional_landsat_repair import JOB, requests
from wildfire_data import DIRECTORY

CODE = "34010404013"
SCENE = "LC08_L2SP_199034_20220626_02_T1"
PRODUCT = "LC08_L2SP_199034_20220626_20220706_02_T1"
BASE = "https://landsateuwest.blob.core.windows.net/landsat-c2/level-2/standard/oli-tirs/2022/199/034/"
SCENE_DATA = dict(id=SCENE, date="2022-06-26", platform="landsat-8",
                  assets={k: BASE + PRODUCT + "/" + PRODUCT + "_" + suffix + ".TIF"
                          for k, suffix in (("red", "SR_B4"), ("nir08", "SR_B5"),
                                            ("qa_pixel", "QA_PIXEL"), ("qa_radsat", "QA_RADSAT"))})


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.work = self.root / FOLDER / CODE / "mainland"
        self.path = self.work / "batches/2022.json"
        self.path.parent.mkdir(parents=True)
        self.body = {"jobs": [JOB]}
        self.study = dict(boundary={}, title="Test", revision="grid")
        write_record(self.root / STATUS, dict(state="running", job="monthly", pendingCount=1, ids=[CODE]))
        write_record(self.root / "regional/municipalities.geojson", {"features": [{"properties": {"id": CODE}}]})
        write_record(self.work.parent / "blocks.json", {"blocks": {"mainland": "grid"}})
        write_record(self.path, dict(complete=False, boundaryRevision="grid",
                                     report={"failedLandsatScenes": [SCENE, SCENE]}))
        self.catalogue = self.work / DIRECTORY / "landsat/catalog-2022-01-01-2022-12-31.json"
        self.catalogue.parent.mkdir(parents=True)
        write_record(self.catalogue, {"boundary": {}, "items": [SCENE_DATA]})
        self.space = self.enterContext(patch("regional_jobs.space", return_value=dict(used=10, limit=500, blocked=None)))

    def test_only_the_original_selection_and_exact_grid_are_recoverable(self):
        state = read_record(self.root / STATUS)
        write_record(self.root / STATUS, dict(state, pending=[{"scenes": []}]))
        self.assertNotIn("landsatRepair", status(self.root))
        write_record(self.root / STATUS, dict(state, pending=[{"scenes": [SCENE]}]))
        self.assertEqual(status(self.root)["landsatRepair"]["state"], "idle")
        self.assertEqual(requests(self.root), {(CODE, "mainland", "grid"): {SCENE}})
        for extra in [{"area": {}}, {"ids": [CODE]}, {"jobs": [JOB, "trees"]}]:
            self.assertRaises(ValueError, selection, self.root, self.body | extra)
        self.assertNotIn("blocked", preview(self.root, self.body))
        self.space.return_value["blocked"] = "Out of space"
        self.assertEqual(preview(self.root, self.body)["blocked"], "Out of space")
        write_record(self.work.parent / "blocks.json", {"blocks": {"mainland": "different", "../": "grid"}})
        self.assertFalse(requests(self.root))
        self.assertIn("blocked", preview(self.root, self.body))

    def test_repair_reuses_saved_files_and_does_not_change_live_audits(self):
        import numpy as np
        before = [p.read_bytes() for p in (self.path, self.root / STATUS)]
        grid = {"mask": np.ones((1, 2), bool)}
        with preparation_lock(self.root / LOCK), \
                patch("regional_ndvi_worker.baseline", return_value=(None, None)), \
                patch("regional_ndvi_worker.blocks", return_value=[("mainland", self.study, grid)]), \
                patch("landsat_history.scene_band", return_value=np.array([[64, 64]], dtype="uint16")) as read:
            self.assertEqual(status(self.root)["landsatRepair"]["state"], "idle")
            result = prepare(self.root, self.body)
            self.assertEqual(result["state"], "complete")
            self.assertEqual(result["done"], 1)
            self.assertIn("1 new", result["detail"])
            self.assertEqual(status(self.root)["landsatRepair"], result)
            self.assertIn("0 new crops saved · 1 already saved", prepare(self.root, self.body)["detail"])
            self.assertEqual(read.call_count, 4)
        self.assertEqual(len(list(self.work.rglob("*.npz"))), 1)
        self.assertEqual(before, [p.read_bytes() for p in (self.path, self.root / STATUS)])

    def test_recovery_prices_only_missing_files_on_the_published_grid(self):
        import numpy as np
        from landsat_history import crop_folder
        from regional_landsat_repair import _crop_name
        (self.work / archive_name("monthly")).touch()
        entry = dict(boundary={}, regionalKey="grid")
        self.enterContext(patch("regional_landsat_repair.read_manifest", return_value=entry))
        target = crop_folder(self.work, self.study) / _crop_name(SCENE_DATA)
        bands = {name: np.ones((1, 2), dtype="uint16") for name in SCENE_DATA["assets"]}
        def check_missing():
            plan = preview(self.root, self.body)
            self.assertEqual(plan["downloadBytes"], 20_000_000)
            self.assertEqual(plan["savedCrops"], 0)
            self.assertFalse(plan["awaitingValidation"])
        check_missing()
        target.write_bytes(b"truncated")
        check_missing()
        np.savez(target, red=bands["red"])
        check_missing()
        np.savez(target, **bands)
        self.space.return_value["blocked"] = "Out of space"
        plan = preview(self.root, self.body)
        self.assertNotIn("blocked", plan)
        self.assertTrue(plan["awaitingValidation"])
        self.assertEqual(plan["savedCrops"], 1)
        self.assertEqual(plan["reportedCrops"], 1)
        for field in ("downloadBytes", "retainedBytes", "workingBytes"):
            self.assertEqual(plan[field], 0)
        entry["regionalKey"] = "other"
        check_missing()
        entry["regionalKey"] = "grid"
        for items in ([], [dict(SCENE_DATA, assets=dict(SCENE_DATA["assets"], red="revised"))]):
            write_record(self.catalogue, {"boundary": {}, "items": items})
            check_missing()

    def test_absent_or_mismatched_scene_cannot_be_fetched(self):
        with patch("regional_ndvi_worker.baseline", return_value=(None, None)), \
                patch("regional_ndvi_worker.blocks", return_value=[("mainland", self.study, {})]), \
                patch("landsat_history.cropped_bands") as read:
            for items in ([], [{**SCENE_DATA, "assets": dict(SCENE_DATA["assets"], red="invalid")}]):
                write_record(self.catalogue, {"boundary": {}, "items": items})
                result = prepare(self.root, self.body)
                self.assertEqual(result["state"], "partial")
                self.assertEqual(len(result["issues"]), 1)
            read.assert_not_called()
        self.assertFalse(read_record(self.path)["complete"])
