"""Municipal moisture crops using an isolated original archive and fake Sentinel-2 scenes."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

try:
    import numpy as np
    from osgeo import gdal, ogr
    from shapely import box, to_wkb
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import ArchiveWriter, read_manifest, write_record
from geodata import ANALYSIS_CRS, NODATA, transform_geometry
import regional_detail as detail
from regional_ndvi import FOLDER

CODE = "34010404013"
FIRST, MIDDLE, LAST = "2021-08-03", "2021-08-05", "2021-08-08"


def geometry(shape):
    projected = ogr.CreateGeometryFromWkb(to_wkb(shape))
    return json.loads(transform_geometry(projected, ANALYSIS_CRS, 4326).ExportToJson())


def scene(day, name):
    return {"id": name, "collection": "sentinel-2-l2a", "properties": {"datetime": day + "T10:00:00Z"}}


class RegionalMoistureTests(unittest.TestCase):
    def setUp(self):
        gdal.UseExceptions()
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.work = self.root / FOLDER / CODE / "mainland"
        self.target = self.work / "regional-ndmi.sqlite"
        # Odd counts of 30 m cells, a hole, and the original archive covering the west.
        land = box(540001, 4080001, 543029, 4083029).difference(box(541801, 4080601, 542199, 4080999))
        (self.root / "regional").mkdir()
        write_record(self.root / "regional/municipalities.geojson", {"features": [
            {"properties": {"id": CODE, "name": "Test town"}, "geometry": geometry(land)}]})
        self.original([FIRST, LAST])
        self.catalogue = self.enterContext(patch("regional.candidates"))
        self.read = self.enterContext(patch("regional.read_asset", side_effect=self.band))
        self.report = Mock()

    def original(self, dates):
        def layer(key, days):
            return {"id": key, "frames": [{"captured": d, "asset": key + "-" + d} for d in days]}

        layers = [layer("ndvi", [MIDDLE]), layer("ndmi", dates)]
        with ArchiveWriter(self.root / "andarax.sqlite") as writer:
            for entry in layers:
                for frame in entry["frames"]:
                    with writer.write_asset(frame["asset"], frame, allow_empty=True):
                        pass
            writer.publish(dict(title="Original", bounds=[], layers=layers, base="ndvi", start=FIRST, end=LAST,
                                coverage=[[FIRST, LAST]], revision="test",
                                boundary=geometry(box(539000, 4079900, 541499, 4083100))))

    def band(self, item, name, grid, receive):
        values = np.full_like(grid["mask"], {"scl": 4, "nir08": .6, "swir16": .2}[name], dtype=np.float32)
        if item["id"] == "cloudy":
            values.fill(9)
        if item["id"] == "empty" and name != "scl":
            values.fill(NODATA)
        if item["id"] == "partial":
            if name == "scl":
                values[:12] = 9
            if name == "nir08":
                values[12:16] = NODATA
                values[16:19] = -.2
        return values

    def build(self, first=FIRST, through=LAST):
        result, = detail.build(self.root, [CODE], "ndmi", first, through, self.report)
        self.assertEqual(result["source"], "ndmi")
        self.assertEqual(result["path"], self.target)
        return result["manifest"]

    def test_original_greenness_dates_alone_cannot_schedule_moisture(self):
        with self.assertRaisesRegex(ValueError, "No matching dates"):
            self.build(MIDDLE, MIDDLE)
        self.catalogue.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_exact_native_grid_only_moisture_bands_and_matching_original_dates(self):
        self.catalogue.return_value = {FIRST: [scene(FIRST, "partial")], MIDDLE: [scene(MIDDLE, "other")]}
        with patch("regional_detail.with_extra_observations", side_effect=AssertionError("NDVI is unrelated")):
            result = self.build()
        self.assertEqual(self.catalogue.call_args.args[1:], (date.fromisoformat(FIRST), date.fromisoformat(LAST), ("ndmi",)))
        self.assertCountEqual([c.args[1] for c in self.read.call_args_list], ["scl", "nir08", "swir16"])
        self.assertEqual(result["coverage"], [[FIRST, FIRST], [LAST, LAST]])
        layer, = result["layers"]
        self.assertEqual(layer["id"], "ndmi")
        self.assertEqual(layer["coverage"], result["coverage"])
        frame, = layer["frames"]
        self.assertEqual(frame["captured"], FIRST)
        self.assertEqual(frame["sourceIds"], ["partial"])
        self.assertEqual(frame["acquisitionTimestamps"], [FIRST + "T10:00:00Z"])
        self.assertEqual(frame["maxZoom"], 13)
        with gdal.Open(str(self.work / frame["values"]["path"])) as data:
            self.assertEqual(data.GetSpatialRef().GetAuthorityCode(None), str(ANALYSIS_CRS))
            self.assertEqual(data.GetRasterBand(1).GetDescription(), "NDMI")
            west, dx, _, north, _, dy = data.GetGeoTransform()
            self.assertEqual((dx, dy, west % 20, north % 20), (20, -20, 0, 0))
            values = data.ReadAsArray()
        row, col = np.indices(values.shape)
        x, y = west + (col + .5) * dx, north + (row + .5) * dy
        inside = ((x > 541499) & (x < 543029) & (y > 4080001) & (y < 4083029)
                  & ~((x > 541801) & (x < 542199) & (y > 4080601) & (y < 4080999)))
        valid = inside & (row >= 19)
        np.testing.assert_array_equal(values != NODATA, valid)
        self.assertTrue(np.allclose(values[valid], .5))
        self.assertEqual(frame["coverage"], round(100 * valid.sum() / inside.sum(), 2))
        self.assertEqual(frame["selectionCoverage"], round((inside & (row >= 12)).sum() / inside.sum() * 100, 2))
        self.assertGreater(frame["selectionCoverage"], frame["coverage"])
        # The missing listing was checked. The later-inserted date was not.
        self.original([FIRST, MIDDLE, LAST])
        self.catalogue.return_value = {MIDDLE: [scene(MIDDLE, "new")]}
        updated = self.build()
        self.assertEqual(updated["coverage"], [[FIRST, FIRST], [MIDDLE, MIDDLE], [LAST, LAST]])
        self.assertEqual([f["captured"] for f in updated["layers"][0]["frames"]], [FIRST, MIDDLE])
        self.assertEqual(updated["retainedDates"], [FIRST])

    def test_selection_counts_overlapping_clear_pixels_once_before_infrared_checks(self):
        self.catalogue.return_value = {FIRST: [scene(FIRST, "partial"), scene(FIRST, "empty")]}
        frame, = self.build()["layers"][0]["frames"]
        self.assertEqual(frame["sourceIds"], ["partial", "empty"])
        self.assertEqual([c.args[0]["id"] for c in self.read.call_args_list if c.args[1] == "scl"],
                         ["partial", "empty"])
        self.assertEqual(frame["selectionCoverage"], 100)
        self.assertLess(frame["coverage"], 100)

    def test_clouds_and_invalid_infrared_are_checked_without_blank_assets(self):
        self.catalogue.return_value = {FIRST: [scene(FIRST, "cloudy")], LAST: [scene(LAST, "empty")]}
        result = self.build()
        self.assertEqual(result["coverage"], [[FIRST, FIRST], [LAST, LAST]])
        self.assertEqual(result["layers"][0]["frames"], [])
        self.assertEqual(self.report.call_args.kwargs["blockProgress"],
                         dict(ready=1, total=1, dates=2, withMaps=0))
        self.assertEqual(list(self.work.rglob("*.tif")), [])
        self.assertEqual([c.args[1] for c in self.read.call_args_list if c.args[0]["id"] == "cloudy"], ["scl"])
        self.read.reset_mock()
        self.build()
        self.read.assert_not_called()

    def test_published_blocks_accumulate_without_counting_clouds_as_maps(self):
        import regional_ndvi_worker
        blocks = list(regional_ndvi_worker.study_blocks(self.root, [CODE], require_calibration=False))
        code, work, base, grid, profile = blocks[0]
        second = work.parent / "mainland-100-200"
        second.mkdir()
        blocks.append((code, second, base, grid, profile))
        self.catalogue.return_value = {FIRST: [scene(FIRST, "clear")], LAST: [scene(LAST, "cloudy")]}
        with patch.object(regional_ndvi_worker, "study_blocks", return_value=iter(blocks)):
            self.build()
        updates = [call.kwargs["blockProgress"] for call in self.report.call_args_list]
        self.assertEqual([u["ready"] for u in updates], sorted(u["ready"] for u in updates))
        self.assertEqual({u["ready"] for u in updates}, {0, 1, 2})
        self.assertEqual(updates[-1], dict(ready=2, total=2, dates=2, withMaps=2))

    def test_interrupt_resume_keep_stronger_map_then_recover(self):
        self.catalogue.return_value = {FIRST: [scene(FIRST, "first")], LAST: [scene(LAST, "last")]}

        def interrupted(item, *args):
            if item["id"] == "last":
                raise TimeoutError("Interrupted")
            return self.band(item, *args)

        self.read.side_effect = interrupted
        with self.assertRaises(TimeoutError):
            self.build()
        self.assertEqual(self.report.call_args.kwargs["blockProgress"]["ready"], 0)
        self.assertFalse(self.target.exists())
        self.assertTrue(self.target.with_suffix(".partial").is_file())
        self.read.reset_mock()
        self.read.side_effect = self.band
        result = self.build()
        self.assertEqual({c.args[0]["id"] for c in self.read.call_args_list}, {"last"})
        first, last = result["layers"][0]["frames"]
        for name in ("partial", "cloudy", "empty"):
            self.catalogue.return_value = {LAST: [scene(LAST, name)]}
            updated = self.build(LAST, LAST)
            self.assertEqual(updated["layers"][0]["frames"], [first, last])
            self.assertEqual(updated["retainedDates"], [LAST])
        self.assertEqual(sum(call.kwargs.get("retainedFrames", 0) for call in self.report.call_args_list), 3)
        self.catalogue.side_effect = TimeoutError("Catalogue unavailable")
        with self.assertRaises(TimeoutError):
            self.build()
        self.assertEqual(read_manifest(self.target), updated)
        self.catalogue.side_effect = None
        self.catalogue.return_value = {LAST: [scene(LAST, "new")]}
        recovered = self.build(LAST, LAST)
        self.assertEqual(recovered["retainedDates"], [])
        self.assertEqual(recovered["layers"][0]["frames"][1]["sourceIds"], ["new"])
