"""The 2014/15 source job must never replace a pilot or publish an incomplete mosaic."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from osgeo import gdal
    from eco_structure_crops import save_tif
    from geodata import NODATA, make_raster, raster_bounds, rectangle, transform_geometry
    import regional_tree_survey as survey
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with GDAL required.") from error

from archive import write_record


class SurveyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        x, y = survey.X, survey.Y
        self.bounds = (x-30, y-60, x+30, y)
        town = transform_geometry(rectangle((x-29, y-59, x+29, y-1)), 25830, 4326)
        (self.root / survey.BOUNDARY).parent.mkdir()
        write_record(self.root / survey.BOUNDARY, {"features": [
            {"properties": {"id": "test", "proposed": True}, "geometry": json.loads(town.ExportToJson())}]})
        self.enterContext(patch.object(survey, "APPROVED", ["test"]))
        self.enterContext(patch.object(survey, "STEP", 3))  # four 30 m windows
        flight = self.root / "flight.json"
        write_record(flight, {"clipBounds": [x-60, y-90, x+60, y+30],
                              "geometry": json.loads(rectangle((x-30, y-60, x+19, y)).ExportToJson())})
        self.enterContext(patch.object(survey, "FLIGHT", flight))
        self.enterContext(patch.object(survey, "space", return_value={"blocked": None}))
        self.enterContext(patch.object(survey, "urlopen", side_effect=AssertionError("Must stay offline")))
        self.wait = self.enterContext(patch.object(survey.time, "sleep"))
        self.fetch = self.enterContext(patch.object(survey, "_request", side_effect=self.fake_response))
        self.progress = Mock()
        self.target = self.root / survey.MOSAIC
        self.pilot = self.root / survey.PILOT / f"{x-30}-{y}-3.tif"
        save_tif(self.pilot, (x-30, y-30, x, y), np.full((12, 12), 9, np.float32), "Pilot", "m")

    def fake_response(self, url, query, *, timeout):
        self.assertEqual(url, survey.WCS)
        if query["REQUEST"] == "GetCapabilities":
            return ("<Capabilities><Abstract>vegetación · 1ª cobertura</Abstract>"
                    "<CoverageId>mdsn_v025</CoverageId></Capabilities>").encode()
        self.assertEqual(query["COVERAGEID"], "mdsn_v025")
        self.assertEqual(query["SCALESIZE"], "x(12),y(12)")
        (w, e), (s, n) = [map(int, field[2:-1].split(",")) for field in query["SUBSET"]]
        values = np.full((12, 12), 2, np.float32)
        values[:4, :4] = 0  # no classified vegetation
        values[4, 4], values[4, 5] = 6, 90  # retain peak height, ignore implausible value
        path = self.root / "response.tif"
        with gdal.GetDriverByName("GTiff").CreateCopy(str(path), make_raster((w, s, e, n), values)):
            pass
        return path.read_bytes()

    def test_pilot_reuse_flight_clip_positive_peak_and_offline_resume(self):
        pilot = self.pilot.read_bytes()
        plan = survey.plan(self.root)
        self.assertEqual((plan["total"], plan["saved"], plan["missing"]), (4, 1, 3))
        result = survey.download(self.root, self.progress)
        self.assertEqual(self.fetch.call_count, 4)  # catalogue and three missing crops
        self.assertEqual(self.pilot.read_bytes(), pilot)
        self.assertEqual(len(list((self.root / survey.TILES).glob("*.tif"))), 3)
        self.assertEqual(result["coverage"], 75)
        self.assertEqual(result["state"], "complete")
        with gdal.Open(str(self.target)) as image:
            self.assertEqual(raster_bounds(image), self.bounds)
            data = image.ReadAsArray()
            self.assertEqual(image.GetRasterBand(1).GetNoDataValue(), NODATA)
        np.testing.assert_equal(data[:3, :3], 9)
        np.testing.assert_equal(data[:, -1], NODATA)  # outside the dated flight
        self.assertEqual(data[0, 3], NODATA)
        self.assertEqual(data[1, 4], 6)
        self.assertEqual(data[2, 4], 2)
        self.fetch.reset_mock()
        self.assertEqual(survey.download(self.root, self.progress), result)
        self.fetch.assert_not_called()

    def test_stop_after_permanent_failure_then_resume_only_missing(self):
        def interrupt(*args, **kwargs):
            if self.fetch.call_count == 3:
                raise HTTPError(survey.WCS, 403, "Denied", {}, None)
            return self.fake_response(*args, **kwargs)

        self.fetch.side_effect = interrupt
        with self.assertRaises(HTTPError):
            survey.download(self.root, self.progress)
        self.wait.assert_not_called()
        self.assertFalse(self.target.exists())
        self.assertFalse(self.target.with_suffix(".building.tif").exists())
        self.assertEqual(survey.status(self.root)["state"], "partial")
        self.assertEqual(survey.status(self.root)["done"], 2)
        self.fetch.reset_mock()
        self.fetch.side_effect = self.fake_response
        self.assertTrue(survey.download(self.root, self.progress)["ready"])
        self.assertEqual(self.fetch.call_count, 3)

    def test_repair_invalid_pilot_in_separate_cache(self):
        self.pilot.write_bytes(b"bad")
        result = survey.download(self.root, self.progress)
        self.assertTrue(result["ready"])
        self.assertEqual(self.pilot.read_bytes(), b"bad")
        self.assertTrue((self.root / survey.TILES / self.pilot.name).is_file())

    def test_refuse_different_vintage_and_respect_retry_after(self):
        self.fetch.side_effect = [HTTPError(survey.WCS, 429, "Rate limited", {"Retry-After": "99"}, None),
                                  b"<Capabilities><CoverageId>mdsn_v025</CoverageId></Capabilities>"]
        with self.assertRaisesRegex(ValueError, "edition"):
            survey.download(self.root, self.progress)
        self.wait.assert_called_once_with(99)
        self.assertFalse(self.target.exists())
        self.assertFalse((self.root / survey.TILES).exists())
