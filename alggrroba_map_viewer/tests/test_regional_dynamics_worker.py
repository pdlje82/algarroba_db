"""Exercise municipal vegetation with an isolated, georeferenced monthly archive."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from osgeo import gdal
    import regional_dynamics_worker as worker
except ImportError as error:
    raise unittest.SkipTest("Run with QGIS Python, SciPy and GDAL.") from error

from archive import read_manifest, readonly
from geodata import ANALYSIS_CRS, NODATA, keep_values, lonlat_bounds, make_raster, rectangle, transform_geometry
from ndvi_monthly import UNCALIBRATED
from ndvi_observations import open_local
from regional_dynamics import current, destination


def polygon(bounds):
    return json.loads(transform_geometry(rectangle(bounds), ANALYSIS_CRS, 4326).ExportToJson())


class RegionalDynamicsTests(unittest.TestCase):
    def setUp(self):
        gdal.UseExceptions()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bounds = (540000, 4080000, 541200, 4080600)
        self.frames = []
        self.monthly = dict(title="Test village", layers=[{"frames": self.frames}], regionalKey="tile",
                            bounds=lonlat_bounds(self.bounds), boundary=polygon(self.bounds),
                            revision="obs", monthlyRelease=False)
        self.block = dict(manifest=self.monthly, id="34010404001", key="mainland",
                          path=self.root / "source" / "test.sqlite")
        self.target = destination(self.root, self.block)
        self.catalog = dict(revision="fire1", features=[{
            "id": "burn", "properties": {"start": "2011-07-14"},
            "geometry": polygon((540000, 4080000, 540600, 4080600))}])

    def add(self, year, months=range(1, 13), uncalibrated=False, estimate=False):
        for m in months:
            pixels = np.zeros((6, 20, 40), np.float32)
            pixels[0] = .2 + (year - 2010) * .01 + m * .01
            pixels[1] = 1
            if uncalibrated:
                pixels[5] = UNCALIBRATED
            # One pixel misses two summer months due to sensor quality.
            if m in (7, 8):
                pixels[5, 1, 1] = UNCALIBRATED
            if m == 3 and estimate:
                pixels[1, 1, 2] = 2
            # This cell needs a previous December to meet the winter rule.
            if m == 1:
                pixels[1, 1, 3] = 0
            name = f"monthly-{year}-{m:02}"
            values = keep_values(self.block["path"], name, make_raster(self.bounds, pixels))
            self.frames.append(dict(periodStart=f"{year}-{m:02}-01", captured=f"{year}-{m:02}-15",
                                    asset=name, values=values))

    def build(self, progress=lambda **_: None):
        result = worker.build_block(self.root, self.block, self.target, self.catalog, progress)
        self.assertTrue(current(read_manifest(self.target), self.monthly, self.catalog))
        return {l["id"].removeprefix("eco-"): {int(f["captured"][:4]): f for f in l["frames"]}
                for l in result["layers"]}

    def values(self, layers, key, year):
        frame = layers[key][year]
        self.assertEqual(frame["captured"], f"{year}-12-31")
        with open_local(self.target.parent, frame["values"]) as ds:
            return ds.ReadAsArray().reshape(-1, 20, 40)

    def test_sparse_calendar_signed_trend_and_fire_windows(self):
        years = [2010, 2011, 2012, 2015, 2016, 2017, 2018, 2019]
        for year in reversed(years):
            self.add(year)
        layers = self.build()
        self.assertEqual(set(layers), {"annual", "summer", "amplitude", "median", "trend",
                                       "winter", "contrast", "quality", "stability"})
        self.assertEqual(sorted(layers["annual"]), years)
        self.assertEqual(sorted(layers["median"]), [2012, 2017, 2018, 2019])
        self.assertEqual(sorted(layers["stability"]), [2012, 2017, 2018, 2019])
        self.assertAlmostEqual(self.values(layers, "winter", 2010)[0, 5, 5], .215)
        self.assertAlmostEqual(self.values(layers, "winter", 2011)[0, 5, 5], .23)
        self.assertAlmostEqual(self.values(layers, "contrast", 2010)[0, 5, 5], -.065)
        self.assertAlmostEqual(self.values(layers, "quality", 2010)[0, 1, 1], 100 * 10 / 12, places=4)
        stability = self.values(layers, "stability", 2012)[0]
        self.assertEqual(stability[5, 5], NODATA)
        self.assertAlmostEqual(stability[5, 30], np.std([.265, .275, .285]))
        self.assertAlmostEqual(self.values(layers, "annual", 2010)[0, 5, 5], .265)
        self.assertAlmostEqual(self.values(layers, "summer", 2010)[0, 5, 5], .28)
        self.assertAlmostEqual(self.values(layers, "amplitude", 2010)[0, 5, 5], .088)
        self.assertEqual(self.values(layers, "annual", 2010)[0, 1, 1], NODATA)
        self.assertEqual(self.values(layers, "annual", 2015)[0, 1, 3], NODATA)
        median = self.values(layers, "median", 2012)[0]
        self.assertEqual(median[5, 5], NODATA)
        self.assertAlmostEqual(median[5, 30], .275)
        trend = self.values(layers, "trend", 2019)[0]
        self.assertAlmostEqual(trend[5, 5], .1, places=6)
        self.assertEqual(trend[1, 3], NODATA)
        with closing(readonly(self.target)) as db:
            self.assertGreater(db.execute("SELECT COUNT(*) FROM tiles").fetchone()[0], 0)
        self.catalog = {"revision": "fire2", "features": []}
        with patch.object(worker.eco, "_observations", side_effect=AssertionError("read monthly data again")):
            layers = self.build()
        self.assertAlmostEqual(self.values(layers, "median", 2012)[0, 5, 5], .275)
        self.assertAlmostEqual(self.values(layers, "stability", 2012)[0, 5, 5], np.std([.265, .275, .285]))

    def test_release_unlocks_sensitivity_and_retires_changed_rasters(self):
        self.add(2010, estimate=True)
        interim = self.build()
        original = self.target.parent / interim["annual"][2010]["values"]["path"]
        self.assertNotIn("sensitivity", interim)
        self.monthly.update(monthlyRelease=True, revision="validated", hasValidatedEstimates=True)
        layers = self.build()
        self.assertFalse(original.exists())
        observed, estimates = self.values(layers, "annual", 2010)
        self.assertAlmostEqual(observed[1, 2], .27)
        self.assertAlmostEqual(estimates[1, 2], .265)
        direct, supported = self.values(layers, "quality", 2010)
        self.assertAlmostEqual(direct[1, 2], 100 * 11 / 12, places=4)
        self.assertEqual(supported[1, 2], 100)
        sensitivity = self.values(layers, "sensitivity", 2010)[0]
        self.assertAlmostEqual(sensitivity[1, 2], -.005)
        self.assertEqual(sensitivity[1, 1], NODATA)
        self.assertEqual(sensitivity[5, 5], 0)

    def test_previous_december_late_arrival_only_refreshes_affected_year(self):
        self.add(2011)
        self.add(2012)
        before = self.build()
        self.assertEqual(self.values(before, "annual", 2011)[0, 1, 3], NODATA)
        self.add(2010, [12])
        self.monthly.update(revision="december")
        with patch.object(worker.eco, "_observations", wraps=worker.eco._observations) as read:
            after = self.build()
            self.assertEqual(read.call_count, 1)
        self.assertGreater(self.values(after, "annual", 2011)[0, 1, 3], 0)
        self.assertEqual(before["annual"][2012], after["annual"][2012])
        self.assertNotIn("median", after)

    def test_incomplete_year_waits_and_unsupported_year_publishes_zero_quality(self):
        self.add(2011, range(1, 12), uncalibrated=True)
        with self.assertRaisesRegex(ValueError, "complete calendar year"):
            self.build()
        self.add(2011, [12], uncalibrated=True)
        layers = self.build()
        self.assertEqual(set(layers), {"annual", "quality"})
        self.assertEqual(layers["annual"], {})
        self.assertTrue((self.values(layers, "quality", 2011) == 0).all())

    def test_interruption_restores_completed_annual_outputs(self):
        self.add(2011)
        self.add(2012)

        def stop(**fields):
            if fields.get("detail") == "2012":
                raise RuntimeError("interrupted")

        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.build(stop)
        self.assertFalse(self.target.exists())
        with patch.object(worker.eco, "_observations", wraps=worker.eco._observations) as read:
            resumed = self.build()
            self.assertEqual(read.call_count, 1)
        self.assertEqual(sorted(resumed["annual"]), [2011, 2012])
