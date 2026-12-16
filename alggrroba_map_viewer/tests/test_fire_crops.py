"""Source equivalence and fallback tests with isolated Landsat crops."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

try:
    import numpy as np
    import regional_fire_comparison as fire
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import ArchiveWriter, write_record
from geodata import NODATA
from landsat_history import BANDS, VERSION, surface_ndvi
from ndvi_monthly import METHOD
from ndvi_observations import signature
from ndvi_series import MONTHLY_LAYER, archive_name
from regional_ndvi import FOLDER
from wildfire_data import DIRECTORY


class FireCrops(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.block = self.root / FOLDER / "34010404013" / "mainland"
        self.boundary = {"type": "Polygon", "coordinates": [[[-2.5, 37], [-2.49, 37], [-2.5, 37.01], [-2.5, 37]]]}
        self.bounds = [540000, 4080000, 540150, 4080120]
        self.clip = dict(bounds=[540060, 4080030, 540150, 4080090], width=3, height=2,
                         mask=np.array([[True, True, False], [True, True, True]]))
        self.scene = {"source": "landsat", "id": "test-scene", "date": "2014-03-23", "platform": "landsat-8",
                      "assets": {name: "asset-" + name for name in BANDS}}
        raw = self.block / DIRECTORY / "landsat" / signature(self.boundary)
        raw.mkdir(parents=True)
        self.path = raw / (signature([VERSION, self.scene["id"], self.scene["assets"]]) + ".npz")
        self.arrays = {name: np.full((4, 5), value, dtype=np.uint16)
                       for name, value in zip(BANDS, [64, 0, 9000, 13500])}
        self.arrays["qa_pixel"][1, 2] = 8
        self.arrays["qa_radsat"][2, 4] = 1
        self.arrays["nir08"][2, 3] = 17300
        np.savez_compressed(self.path, **self.arrays)

    def publish(self, **changes):
        revision = signature([METHOD, self.boundary, self.bounds])
        write_record(self.block.parent / "blocks.json", {"blocks": {"mainland": revision}})
        spec = dict(crs="25830", shape=[4, 5], transform=[540000., 30., 0., 4080120., 0., -30.])
        spec.update(changes)
        frame = {"asset": "monthly-test", "values": spec}
        with ArchiveWriter(self.block / archive_name("monthly")) as writer:
            with writer.write_asset("monthly-test", frame, allow_empty=True):
                pass
            writer.publish(dict(title="test", bounds=[], boundary=self.boundary, base=MONTHLY_LAYER,
                                layers=[dict(id=MONTHLY_LAYER, frames=[frame])], coverage=[],
                                regionalKey=revision, revision="test", start="2014-03-01", end="2014-03-31"))

    def source(self):
        return fire.FireObservations(self.root, self.root / "fire", {"boundary": self.boundary}, Mock())

    def test_exact_scene_uses_raw_window_and_fire_mask_with_only_one_lookup(self):
        self.publish()
        source = self.source()
        with patch.object(fire, "read_manifest", wraps=fire.read_manifest) as opened, \
                patch.object(fire, "scene_ndvi", side_effect=AssertionError("unexpected network read")):
            for _ in range(2):
                result = source.read(self.scene, self.clip)
                expected = surface_ndvi([self.arrays[name][1:3, 2:5] for name in BANDS], self.clip["mask"])
                np.testing.assert_array_equal(result, expected)
                self.assertEqual(np.count_nonzero(result != NODATA), 3)
            self.source().read(self.scene, self.clip)
            self.assertEqual(opened.call_count, 1)

    def test_changed_scene_or_band_misalignment_or_partial_rectangle_falls_back(self):
        self.publish()
        source = self.source()
        source.signer = object()
        changed = dict(self.scene, assets=dict(self.scene["assets"], red="another-product"))
        with patch.object(fire, "scene_ndvi", return_value="standard") as read:
            self.assertEqual(source.read(changed, self.clip), "standard")
            self.assertEqual(source.read(dict(self.scene, id="replacement"), self.clip), "standard")
            for dx in (-1, 30):
                left, bottom, right, top = self.clip["bounds"]
                shifted = dict(self.clip, bounds=[left + dx, bottom, right + dx, top])
                self.assertEqual(source.read(self.scene, shifted), "standard")
            self.assertEqual(read.call_count, 4)

    def test_misregistered_source_grid_is_rejected(self):
        self.publish(transform=[540030., 30., 0., 4080120., 0., -30.])
        self.assertIsNone(self.source().saved_landsat(self.scene, self.clip))

    def test_corrupt_mismatched_and_skipped_bands_are_not_evidence(self):
        self.publish()
        source = self.source()
        self.path.write_bytes(b"interrupted")
        self.assertIsNone(source.saved_landsat(self.scene, self.clip))
        for bad in (np.zeros((2, 3), np.uint16), np.zeros((4, 5), np.float32),
                    np.zeros((4, 5), np.uint16), np.full((4, 5), 65535, np.uint16)):
            np.savez_compressed(self.path, **dict(self.arrays, red=bad))
            self.assertIsNone(source.saved_landsat(self.scene, self.clip))
