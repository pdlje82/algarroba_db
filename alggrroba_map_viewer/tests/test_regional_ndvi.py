"""Regional NDVI tests run against isolated data using QGIS Python."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

try:
    import numpy as np
    from osgeo import gdal, ogr
    from shapely import box, to_wkb, union_all
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import write_record
from geodata import ANALYSIS_CRS, NODATA, transform_geometry
from ndvi_monthly import build_from_sources
from ndvi_monthly_model import month_bounds
from ndvi_monthly_sources import _write_observation
from ndvi_series import REPORTS, archive_name
from regional_ndvi import FOLDER, products
from regional_ndvi_worker import blocks, interim, native_frames, phases, source_batch

CODE = "34010404013"
JAN = date(2008, 1, 1), date(2008, 1, 31)
PROFILE = {"reference": "hls", "sourceTransforms": {
    "hls": {"coefficients": [1., 0.]}, "landsat-5": {"coefficients": [1., .05]}}}


def feature(shape):
    polygon = ogr.CreateGeometryFromWkb(to_wkb(shape))
    geom = json.loads(transform_geometry(polygon, ANALYSIS_CRS, 4326).ExportToJson())
    return {"properties": {"id": CODE, "name": "Test town"}, "geometry": geom}


class RegionalNdviTests(unittest.TestCase):
    def setUp(self):
        gdal.UseExceptions()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.work = self.root / FOLDER / CODE / "mainland"
        self.work.mkdir(parents=True)
        self.land = box(540000, 4080000, 543000, 4083000)
        self.existing = box(539000, 4079900, 541500, 4083100)
        self.key, self.base, self.grid = next(blocks(feature(self.land), self.existing))
        write_record(self.work.parent / "blocks.json", {"blocks": {self.key: self.base["revision"]}})
        self.progress = Mock()

    def observation(self):
        path = self.work / "sources/andarax/day.tif"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = np.where(self.grid["mask"], .41, NODATA).astype(np.float32)
        return _write_observation(self.work, path, self.grid, data, {
            "date": "2008-01-15", "family": "landsat-5", "sourceIds": ["LT5-local"]})

    def test_island_separated_and_base_overlap_excluded(self):
        self.assertEqual(self.grid["mask"].sum(), 5000)
        self.assertTrue(all(v % 30 == 0 for v in self.grid["bounds"]))
        island = box(534000, 3980100, 534300, 3980400)
        rows = list(blocks(feature(union_all([self.land, island])), self.existing))
        self.assertEqual([(k, grid["mask"].sum()) for k, _, grid in rows], [("mainland", 5000), ("alboran", 100)])
        with self.assertRaises(ValueError):
            products(self.root, ["../x"])

    def test_schedule_has_no_silent_holes_or_double_votes(self):
        last = date(2026, 11, 30)
        schedule = phases(last)
        self.assertEqual(schedule[0], [JAN])
        self.assertTrue(all(2013 <= start.year <= 2019 for start, _ in schedule[-1]))
        months = [m for phase in schedule for period in phase for m in month_bounds(*period)]
        self.assertEqual(sorted(months), month_bounds(JAN[0], last))

    def test_failed_inventory_is_retried_and_successful_crops_reused(self):
        observation = self.observation()
        with patch("regional_ndvi_worker.prepare_monthly_sources") as prepare:
            prepare.return_value = [], {"backfillComplete": False, "blockers": ["NASA unavailable"]}
            with self.assertRaisesRegex(ValueError, "NASA unavailable"):
                source_batch(self.work, self.base, self.grid, *JAN, self.progress)
            prepare.return_value = [observation], {"backfillComplete": True}
            for _ in range(2):
                result = source_batch(self.work, self.base, self.grid, *JAN, self.progress)
                self.assertEqual(result["records"], [observation])
            self.assertEqual(prepare.call_count, 2)
            (self.work / observation["path"]).unlink()
            source_batch(self.work, self.base, self.grid, *JAN, self.progress)
            self.assertEqual(prepare.call_count, 3)

    def test_sparse_interim_archive_and_verified_release(self):
        record = self.observation()
        for period in (JAN, (date(2008, 3, 1), date(2008, 3, 31))):
            interim(self.work, self.base, self.grid, month_bounds(*period), [record], PROFILE, self.progress)
        item, = products(self.root, [CODE])
        self.assertFalse(item["complete"])
        self.assertEqual(len(item["manifest"]["coverage"]), 2)
        first, third = item["manifest"]["layers"][0]["frames"]
        self.assertEqual(third["ndviQuality"]["missing"], 5000)
        self.assertEqual(first["ndviQuality"]["estimated"], 0)
        with gdal.Open(str(self.work / first["values"]["path"])) as data:
            self.assertEqual(data.RasterCount, 8)
            band = data.ReadAsArray()
            self.assertTrue(np.allclose(band[0][self.grid["mask"]], .46))
            self.assertTrue(np.all(band[1][self.grid["mask"]] == 1))

        fire = {"id": "test-fire", "properties": {"start": "2008-02-01"}, "geometry": self.base["boundary"]}
        (self.work / REPORTS).mkdir(parents=True, exist_ok=True)
        _, _, report = build_from_sources(
            self.work, self.work / archive_name("monthly"), self.base, self.grid,
            month_bounds(JAN[0], date(2008, 3, 31)), [record], {"backfillComplete": True},
            self.work, self.progress, sensor_profile=PROFILE, fire_catalog={"features": [fire], "revision": "fire-a"})
        self.assertEqual(report["fireBreaks"][0]["id"], "test-fire")
        final, = products(self.root, [CODE])
        self.assertTrue(final["manifest"]["monthlyRelease"])
        self.assertFalse(final["manifest"]["hasValidatedEstimates"])
        self.assertEqual(final["manifest"]["fireRevision"], "fire-a")
        self.assertEqual(len(final["manifest"]["layers"][0]["frames"]), 3)

    def test_detail_archive_uses_exact_base_windows_and_does_not_replace_other_dates(self):
        import regional_detail

        observed = self.observation()
        first = date(2020, 5, 1)
        last = date(2020, 5, 3)
        layer = {"id": "ndvi-3day-hls", "frames": []}
        sources = [(first, {"raster": observed["path"], "clearPixels": 5000})]
        study = [(CODE, self.work, self.base, self.grid, PROFILE)]
        with patch("regional_ndvi_worker.study_blocks", return_value=study), \
                patch("ndvi_observations.prepare_observations", return_value=sources) as read, \
                patch("regional_detail.selection") as selection:
            for start, center, end in [(first, date(2020, 5, 2), last),
                                       (date(2020, 5, 4), date(2020, 5, 5), date(2020, 5, 6))]:
                selection.return_value = layer, [{"periodStart": str(start), "captured": str(center), "periodEnd": str(end)}]
                item, = regional_detail.build(self.root, [CODE], "hls", start, end, self.progress)
            self.assertIsNone(read.call_args.args[-1])
            self.assertEqual(item["source"], "hls")
            frames = item["manifest"]["layers"][0]["frames"]
            self.assertEqual([frame["captured"] for frame in frames], ["2020-05-02", "2020-05-05"])
            self.assertEqual(frames[0]["ndviQuality"]["observed"], 5000)
            self.assertEqual(frames[1]["ndviQuality"]["missing"], 5000)
            self.assertEqual(products(self.root, [CODE]), [])

    def test_pixel_inspection_is_scoped_to_selected_town_date_and_view(self):
        import eco_pixels
        import regional_pixels
        from regional_runtime import selection_key

        interim(self.work, self.base, self.grid, month_bounds(*JAN), [self.observation()], PROFILE, self.progress)
        town = feature(self.land)
        write_record(self.root / "regional/municipalities.geojson", {"features": [town]})
        point = ogr.CreateGeometryFromJson(json.dumps(self.base["boundary"])).Centroid()
        body = {"asset": f"rg-{selection_key([CODE])}-evidence-2008-01-01",
                "lon": point.GetX(), "lat": point.GetY()}
        with patch.object(regional_pixels, "_single", eco_pixels._inspect):
            obs = regional_pixels.block(self.root, body)
            self.assertEqual(obs["values"], [1])
            self.assertEqual(obs["resolution"], 30)
            self.assertFalse(regional_pixels.block(self.root, {**body, "lon": -2.0})["available"])
            body["asset"] = body["asset"].replace("2008-01", "2008-02")
            self.assertFalse(regional_pixels.block(self.root, body)["available"])

    def test_detail_sentinel_only_renders_matching_days_and_reuses_asset(self):
        import regional_detail

        day = "2021-08-03"
        selected = ({"id": "ndvi"}, [{"captured": day}])
        study = [(CODE, self.work, self.base, self.grid, PROFILE)]
        scene = {"id": "S2A_a", "collection": "sentinel-2-l2a", "properties": {"datetime": day + "T10:00:00Z"}}

        def mock_band(item, band, grid, receive):
            return np.full_like(grid["mask"], {"scl": 4., "red": .2, "nir": .6}[band], dtype=np.float32)

        with patch("regional_ndvi_worker.study_blocks", return_value=study), \
                patch("regional_detail.selection", return_value=selected), \
                patch("regional.candidates", return_value={day: [scene], "2021-08-02": [scene]}), \
                patch("regional.read_asset", side_effect=mock_band) as read:
            for _ in range(2):
                item, = regional_detail.build(self.root, [CODE], "sentinel-2", "2021-08-01", day, self.progress)
            self.assertEqual(read.call_count, 4)
            self.assertEqual(item["source"], "sentinel-2")
            frame, = item["manifest"]["layers"][0]["frames"]
            self.assertEqual(frame["captured"], day)
            native = native_frames(self.root, self.work, self.base, date(2021, 8, 1), date(2021, 8, 31))
            self.assertEqual(native[day], (self.work, frame))
            self.assertEqual(frame["values"]["transform"][1], 10)
            with gdal.Open(str(self.work / frame["values"]["path"])) as data:
                band = data.ReadAsArray()
                self.assertTrue(np.allclose(band[band != NODATA], .5))
