"""The inspection panel reports native values, not the colours of display tiles."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eco_pixels as pixels

try:
    import numpy as np
    from osgeo import gdal
    from geodata import make_raster
except ImportError:
    gdal = None


class RequestTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "values").mkdir()
        (self.root / "andarax.sqlite").touch()
        self.body = dict(lon=-2.9, lat=36.9, asset="ndvi-sample", layer="ndvi")

    def test_numeric_access_requires_published_value_inside_data_folder(self):
        with patch.object(pixels, "_request") as reader:
            for updates in ({"asset": "../outside"}, {"lon": float("nan")}, {"lat": True}, {"archive": ".."}):
                with self.assertRaises(ValueError):
                    pixels.block(self.root, self.body | updates)
            (self.root / "outside.tif").touch()
            fake = {"ndvi-sample": [("ndvi", "values/../outside.tif", "2019-01-01", [], None, None, None)]}
            with patch.object(pixels, "_frames", return_value=fake):
                with self.assertRaises(ValueError):
                    pixels.block(self.root, self.body)
            with patch.object(pixels, "_frames", return_value={}):
                self.assertFalse(pixels.block(self.root, self.body)["available"])
            reader.assert_not_called()

    def test_moisture_reads_use_moisture_units_and_ignore_the_old_generic_mode(self):
        (self.root / "values/test.tif").touch()
        fake = {key + "-sample": [(key, "values/test.tif", "2019-01-01", [], None, None, None)]
                for key in ("ndvi", "ndmi")}
        with patch.object(pixels, "_frames", return_value=fake), patch.object(pixels, "_request", return_value={}):
            for mode in ("ndmi", "ndvi", None):
                result = pixels.block(self.root, self.body | dict(asset="ndmi-sample", layer="ndmi", mode=mode))
                self.assertEqual(result["mode"], "ndmi")
            with self.assertRaisesRegex(ValueError, "Unknown observation"):
                pixels.block(self.root, self.body | dict(mode="ndmi"))

    def test_elevation_is_numeric_but_shaded_relief_and_aerial_views_are_visual(self):
        manifest = {"layers": [{"id": layer, "frames": [{"asset": layer, "values": {"path": "values/test.tif"}}]}
                               for layer in ("elevation", "relief", "hillshade", "aerial", "rgb")]}
        with patch.object(pixels, "read_manifest", return_value=manifest):
            self.assertEqual(list(pixels._frames(self.root / "al20.sqlite", 0)), ["elevation"])

    def test_monthly_display_variant_resolves_to_parent_file_and_compact_cache(self):
        (self.root / "andarax.ndvi-monthly-fused.sqlite").touch()
        (self.root / "values/month.tif").touch()
        parent = "ndvi-monthly-fused-june"
        frame = {"asset": parent, "captured": "2021-06-01", "values": {"path": "values/month.tif"},
                 "monthlyViews": {"difference": {"asset": parent+"-difference"}}}
        manifest = {"layers": [{"id": pixels.MONTHLY, "frames": [frame]}]}
        body = self.body | {"layer": pixels.MONTHLY, "asset": parent+"-difference", "compact": True}
        with patch.object(pixels, "read_manifest", return_value=manifest), \
                patch.object(pixels, "_request", return_value={"values": [.19]}) as request:
            self.assertEqual(pixels.block(self.root, body)["mode"], "difference")
            self.assertEqual(pixels.block(self.root, body)["captured"], "2021-06-01")
            self.assertEqual(request.call_count, 1)
            self.assertEqual(pixels.block(self.root, body | {"asset": parent})["mode"], "ndvi")
            self.assertEqual(request.call_count, 2)

    def test_batch_keeps_order_and_isolates_bad_coordinates_and_cell_errors(self):
        (self.root / "values/test.tif").touch()
        fake = {"ndvi-sample": [("ndvi", "values/test.tif", "2019-01-01", [], None, None, None)]}
        a = dict(lon=-2.9, lat=36.9)
        b = dict(lon=-2.85, lat=36.95)
        invalid = [None, dict(lon=float("nan"), lat=37), dict(lon=True, lat=37),
                   dict(a, asset="other"), dict(lat=37), dict(lon=-100, lat=37)]
        body = dict(asset="ndvi-sample", layer="ndvi", points=[a, *invalid, b, a])
        result = {"readings": [{"values": [.23]}, {"error": "Missing cell"}]}
        with patch.object(pixels, "_frames", return_value=fake), patch.object(pixels, "_request", return_value=result) as read:
            readings = pixels.block(self.root, body)["readings"]
            self.assertEqual(len(readings), len(body["points"]))
            self.assertEqual(readings[0]["values"], [.23])
            self.assertEqual(readings[-1], readings[0])
            self.assertEqual(readings[-2]["error"], "Missing cell")
            self.assertTrue(all(not row["available"] for row in readings[1:-1]))
            self.assertEqual(read.call_count, 1)
            self.assertEqual(read.call_args.args[-1], ((-2.9, 36.9), (-2.85, 36.95)))
            json.dumps(readings, allow_nan=False)

    def test_repeated_weather_asset_distinguishes_daily_and_interval_and_requires_complete_data(self):
        (self.root / "al20.sqlite").touch()
        (self.root / "values/test.csv").write_text(
            "date,longitude,latitude,rain_mm,tmin_c,tmax_c\n"
            "2022-05-01,-2.95,36.95,1.5,8,22\n"
            "2022-05-02,-2.95,36.95,4,9,24\n"
            "2022-05-02,-2.85,36.95,1,7,23\n", encoding="utf-8")
        item = {"asset": "weather-demo", "captured": "2022-05-02"}
        frames = [item | {"interval": "daily", "start": "2022-05-02", "days": 1},
                  item | {"interval": "slot", "start": "2022-05-01", "days": 2}]
        data = {"path": "values/test.csv", "bounds": [-3., 36.9, -2.8, 37.], "gridSpacing": .1}
        layer = {"kind": "weather", "id": "pti-rain", "values": data, "frames": frames}
        body = self.body | item | {"archive": "al20", "layer": "pti-rain"}
        with patch.object(pixels, "read_manifest", return_value={"layers": [layer]}):
            with self.assertRaises(ValueError):
                pixels.block(self.root, body)
            day = pixels.block(self.root, body | {"interval": "daily"})
            self.assertEqual(day["values"], [4, 1])
            slot = pixels.block(self.root, body | {"interval": "slot"})
            self.assertEqual(slot["values"], [5.5, None])
            self.assertEqual(slot["crs"], "4326")
            points = [dict(lon=lon, lat=36.95) for lon in (-2.85, -2.95, -2.7)]
            batch = pixels.block(self.root, dict(item, archive="al20", layer="pti-rain", interval="daily",
                                                 points=points))["readings"]
            self.assertEqual([r["values"] for r in batch], [[1], [4], [None]])
            for r in batch:
                self.assertEqual((r["width"], r["height"]), (1, 1))
                self.assertTrue(0 <= r["x"][0] < 1 and 0 <= r["y"][0] < 1)


@unittest.skipUnless(gdal, "Requires QGIS Python with GDAL.")
class CellTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = str(Path(folder.name) / "pixels.tif")
        self.grid = (499360, 4090000, 500640, 4091280)

    def test_observed_mode_masks_estimates_and_preserves_dates(self):
        stack = np.full((8, 128, 128), -9999., np.float32)
        stack[:, 0, :3] = np.array([[.33, .42, -9999], [1, 2, 0], [1, 1, -9999], [1, 40, -9999],
                                     [1, 0, 0], [2, 2, 0], [.1, .2, -9999], [-.12, .07, -9999]])
        units = ["NDVI", "class", "days since 2008-01-01", "days since 2008-01-01",
                 "dates", "bitmask", "NDVI", "NDVI"]
        ds = make_raster(self.grid, stack, units=units)
        with gdal.Translate(self.file, ds):
            pass
        def read(mode):
            return pixels._read(self.file, 0, pixels.MONTHLY, mode, 0, 0, 4)
        shown = read("ndvi")
        self.assertEqual(shown["values"][:3], [.33, .42, None])
        self.assertEqual(shown["evidence"][:3], [1, 2, 0])
        self.assertEqual(shown["epoch"], "2008-01-01")
        self.assertEqual(shown["lastDay"][:3], [1, 40, None])
        self.assertEqual(read("observed")["values"][:3], [.33, None, None])
        self.assertEqual(read("evidence")["values"][:3], [1, 2, 0])
        self.assertEqual(read("difference")["values"][:3], [-.12, .07, None])
        json.dumps(shown, allow_nan=False)

    def test_rain_trend_and_period_support_are_from_the_same_pixel(self):
        for layer, values, fields in [
            ("eco-rain-trend", [-4, -15, 2, 18], ["values", "lower", "upper", "years"]),
            ("eco-rain-difference", [-50, 300, 250], ["values", "earlier", "later"]),
        ]:
            stack = np.full((len(values), 2, 2), -9999., np.float32)
            stack[:, 0, 0] = values
            ds = make_raster(self.grid, stack, units=["mm"] * len(values))
            with gdal.Translate(self.file, ds):
                pass
            shown = pixels._read(self.file, 0, layer, "ndvi", 0, 0, 2)
            for field, value in zip(fields, values):
                self.assertEqual(shown[field], [value, None, None, None])

    def test_exact_native_location_scale_offset_and_outside_grid(self):
        values = np.arange(128**2, dtype=np.int16).reshape(128, 128)
        ds = make_raster(self.grid, values, units=["mm"])
        ds.GetRasterBand(1).SetScale(.1)
        ds.GetRasterBand(1).SetOffset(-5)
        with gdal.Translate(self.file, ds):
            pass
        projection = pixels._projection(25830)
        lon, lat = -3., 36.958
        x, y, _ = projection.TransformPoint(lon, lat)
        row, col = int((self.grid[3]-y)//10), int((x-self.grid[0])//10)
        self.assertTrue(0 <= row < 128)
        shown = pixels._inspect(self.file, 0, "eco-rain", "ndvi", lon, lat, False)
        ix = int(shown["x"][0]) + int(shown["y"][0]) * shown["width"]
        self.assertAlmostEqual(shown["values"][ix], values[row, col] * .1 - 5)
        cell = pixels._inspect(self.file, 0, "eco-rain", "ndvi", lon, lat, True)
        self.assertEqual(cell["values"][0], shown["values"][ix])
        missing = pixels._inspect(self.file, 0, "eco-rain", "ndvi", -2.6, 37., True)
        self.assertEqual(missing["values"], [None])
        with patch.object(gdal, "Open", wraps=gdal.Open) as opened:
            group = pixels._inspect_many(self.file, 0, "eco-rain", "ndvi", [(lon, lat), (-2.6, 37.)])
            self.assertEqual(group["readings"], [cell, missing])
            self.assertEqual(opened.call_count, 1)

    def test_browser_local_transform_agrees_with_utm_inside_block(self):
        lon, lat = -2.61, 36.88
        transform = (493590., 10., 0., 4107810., 0., -10.)
        x, y = pixels._coordinates(25830, transform, lon, lat)
        for a, b in ((-.005, .006), (.011, -.009), (0., -.008)):
            dx, dy, _ = pixels._projection(25830).TransformPoint(lon+a, lat+b)
            terms = [1., a, b, a*a, a*b, b*b]
            self.assertAlmostEqual(np.dot(terms, x), (dx - transform[0])/10, places=4)
            self.assertAlmostEqual(np.dot(terms, y), (transform[3] - dy)/10, places=4)


if __name__ == "__main__":
    unittest.main()
