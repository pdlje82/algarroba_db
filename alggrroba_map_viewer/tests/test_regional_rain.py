"""Verify the offline rainfall reader, municipal weighting and reuse without a network."""

from contextlib import closing, nullcontext
from datetime import date
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from PIL import Image
    from shapely.geometry import box
    import regional_rain as read
    import regional_rain_build as build
    import regional_runtime
    import regional_stats
    import regional_terrain
    from regional_terrain_stats import _grids, _indices
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with NumPy, Shapely and Pillow required.") from error


class RegionalRainTests(unittest.TestCase):
    def test_extreme_rainfall_clamps_to_the_highest_palette_colour(self):
        palette = [[-10, "#004466"], [10, "#0066aa"]]
        self.assertEqual(read._colour(-123, palette), (0, 68, 102))
        self.assertEqual(read._colour(123, palette), (0, 102, 170))

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.root / read.ARCHIVE
        self.target.parent.mkdir(parents=True)
        self.west = box(-2.5, 37, -2.48125, 37.025)
        self.east = box(-2.48125, 37, -2.45, 37.025)
        self.shapes = {"A": self.west, "B": self.east}
        self.daily = np.tile([[[1., 3.]]], (63, 1, 1))
        self.meta = {"ids": ["A", "B"], "start": "2008-01-01", "end": "2008-03-03",
                     "grid": {"north": 37.025, "west": -2.5, "step": .025, "width": 2, "height": 1}}
        self.weights = {"A": np.array([.75, 0]), "B": np.array([.25, 1])}

    def publish(self):
        with closing(sqlite3.connect(self.target)) as db:
            build._publish(db, self.shapes, self.daily, self.weights, self.meta, lambda **f: None)

    def test_analysis_refresh_is_independent_of_the_regional_publisher(self):
        from archive import preparation_lock, write_record
        from eco_api import preview, selection
        from eco_worker import prepare
        from regional_jobs import LOCK, STATUS
        body = {"jobs": ["regionalRain"]}
        for extra in ({"ids": ["A"]}, {"jobs": ["regionalRain", "rain"]}, {"rain": {}}):
            self.assertRaises(ValueError, selection, self.root, body | extra)
        with patch("regional_jobs.space", return_value={"used": 5, "limit": 20, "blocked": None}) as space:
            self.assertIn("blocked", preview(self.root, body))
            write_record(self.root / "regional/municipalities.geojson", {})
            write_record(self.root / STATUS, {"state": "running", "job": "monthly"})
            old = (self.root / STATUS).read_bytes()
            with preparation_lock(self.target):
                self.assertIn("already running", preview(self.root, body)["blocked"])
            with preparation_lock(self.root / LOCK), patch.object(build, "observations", return_value=(
                    self.shapes, self.daily, self.weights, self.meta)):
                self.assertNotIn("blocked", preview(self.root, body))
                result = prepare(self.root, body)
                self.assertEqual(result["state"], "complete")
                self.assertIn("2 municipalities through 2008-03-03", result["detail"])
                self.assertEqual(read.status(self.root)["monthlyEnd"], "2008-02-29")
                self.assertEqual(old, (self.root / STATUS).read_bytes())
            space.return_value["blocked"] = "Out of space"
            self.assertEqual(preview(self.root, body)["blocked"], "Out of space")
            with self.assertRaisesRegex(ValueError, "Out of space"):
                prepare(self.root, body)

    def test_rain_refresh_keeps_the_existing_release_on_missing_municipalities(self):
        self.publish()
        old = self.target.read_bytes()
        with patch("regional_jobs.space", return_value={"blocked": None}), patch.object(
                build, "observations", return_value=(None, None, None, dict(self.meta, ids=["B"]))):
            with self.assertRaisesRegex(ValueError, "omits saved"):
                build.build(self.root, lambda **fields: None)
        self.assertEqual(old, self.target.read_bytes())

    def test_rain_refresh_waits_for_windows_reader(self):
        with patch.object(Path, "replace", side_effect=[PermissionError(), None]) as replace, \
                patch.object(build.time, "sleep"):
            build._replace_rain(self.target.with_suffix(".partial"), self.target)
        self.assertEqual(replace.call_count, 2)

    def test_complete_periods_and_surface_weighting(self):
        self.assertFalse(read.status(self.root)["ready"])
        self.publish()
        result = read.history(self.root, ["A", "B", "B"], compare=True)
        self.assertEqual(len(result["series"]), 2)  # partial March is withheld
        np.testing.assert_allclose([row["rain"] for row in result["series"]], [62, 58], atol=1e-5)  # leap year
        self.assertAlmostEqual(result["municipalities"]["B"][0]["rain"], 80.6, places=4)
        self.assertEqual(result["municipalities"]["A"][0]["rain"], 31)
        self.assertEqual(read.status(self.root)["monthlyEnd"], "2008-02-29")
        self.assertEqual(read.history(self.root, ["A"], "daily")["series"][0]["rain"], 1.)
        self.assertEqual(read.history(self.root, ["A", "unprepared"])["series"][0]["rain"], None)

    def test_unsupported_coast_never_means_zero(self):
        self.daily[:, 0, 0] = np.nan
        self.publish()
        history = read.history(self.root, ["A", "B"], compare=True)
        self.assertEqual(history["coverage"], 50)
        self.assertEqual(history["series"][0]["rain"], 93)
        self.assertIsNone(history["municipalities"]["A"][0]["rain"])
        self.assertIsNone(read.sample(self.root, ["A"], "2008-02-01", "monthly", -2.49, 37.01))

    def test_missing_day_is_not_a_dry_day_or_complete_month(self):
        self.daily[16, 0, 0] = np.nan
        self.daily[17] = 0
        self.publish()
        daily = read.history(self.root, ["A", "B"], "daily")["series"]
        self.assertIsNone(daily[16]["rain"])
        self.assertEqual(daily[17]["rain"], 0)
        self.assertIsNone(read.history(self.root, ["A", "B"])["series"][0]["rain"])
        self.assertAlmostEqual(read.history(self.root, ["A", "B"])["series"][1]["rain"], 58, places=5)

    def test_probe_batch_keeps_native_cells_and_boundary_selection_across_dates(self):
        import eco_pixels

        self.publish()
        points = [dict(lon=lon, lat=37.01) for lon in (-2.49, -2.46)]
        def monthly(month):
            return eco_pixels.block(self.root, {"asset": f"rg-1-rainmonthly-2008-{month}-01", "points": points})["readings"]
        with patch.object(regional_runtime, "decode", return_value=["A"]):
            self.assertEqual([r["values"] for r in monthly("01")], [[31], [None]])
            self.assertEqual([r["values"] for r in monthly("02")], [[29], [None]])
        with patch.object(regional_runtime, "decode", return_value=["A", "B"]):
            self.assertEqual([r["values"] for r in monthly("02")], [[29], [87]])

    def test_marker_polygon_and_frame_use_the_native_grid(self):
        self.publish()
        point = {"type": "Point", "coordinates": [-2.49, 37.01]}
        self.assertEqual(read.sample(self.root, ["A"], "2008-02-01", "monthly", *point["coordinates"]), 29)
        self.assertEqual(read.spatial_history(self.root, ["A"], point)["series"][0]["rain"], 31)
        with self.assertRaises(ValueError):
            read.spatial_history(self.root, ["B"], point)
        polygon = box(-2.49, 37.001, -2.46, 37.024).__geo_interface__
        result = build.spatial_history(self.root, ["A"], polygon)
        self.assertAlmostEqual(result["series"][0]["rain"], 31)
        result = build.spatial_history(self.root, ["A", "B"], polygon)
        self.assertAlmostEqual(result["series"][0]["rain"], 62, places=1)
        with self.assertRaises(ValueError):
            build.spatial_history(self.root, ["A"], box(-3, 37, -2.8, 37.1).__geo_interface__)
        for lon, expected in ((-2.49, 255), (-2.46, 0)):
            z = 13
            x, y = read._mx(lon) * 2**z, read._my(37.01) * 2**z
            png = read.render_tile(self.root, ["A"], "2008-01-01", "daily", z, int(x), int(y))
            image = Image.open(BytesIO(png))
            self.assertEqual(image.getpixel((int(x * 256) % 256, int(y * 256) % 256))[3], expected)
        with self.assertRaises(ValueError):
            read.render_tile(self.root, ["A"], "2008-03-01", "monthly", 8, 127, 108)

    def test_complete_cross_year_seasons_and_signed_changes(self):
        years = 365 * 10 + 3  # 2008 through 2017, three leap days
        values = np.ones((years, 1, 1), dtype=np.float32)
        periods = {key: (dates, amount) for key, dates, amount, _ in build._periods(values, self.meta)}
        self.assertEqual(len(periods["annual"][0]), 10)
        self.assertEqual(len(periods["winter"][0]), 9)
        self.assertEqual(float(periods["winter"][1][0, 0, 0]), 90)
        self.assertIn("trend", periods)
        self.assertIn("confidence", periods)
        self.assertEqual(periods["anomaly"][1][0, 0, 0], 0)
        self.assertAlmostEqual(float(periods["anomaly"][1][1, 0, 0]), .7)
        self.assertAlmostEqual(float(periods["difference"][1][0, 0, 0]), -.2, places=4)

    def test_long_record_preserves_recent_anomalies_and_compares_climate_normals(self):
        first = date(1961, 1, 1)
        self.assertEqual(build.START, first)
        values = np.full(((date(2026, 1, 1) - first).days, 1, 1), 2., np.float32)
        values[(date(2008, 1, 1) - first).days:] = 1.
        info = {"start": str(first)}
        periods = {key: (dates, amount) for key, dates, amount, _ in build._periods(values, info)}
        self.assertEqual(periods["daily"][0][0], first)
        self.assertEqual(periods["daily"][0][-1], date(2025, 12, 31))
        self.assertEqual(len(periods["annual"][0]), 65)
        self.assertEqual(len(periods["winter"][0]), 64)
        self.assertEqual(periods["monthly"][1][37, 0, 0], 58.)  # February 1964
        self.assertEqual(info["anomalyYears"], [2008, 2025])
        self.assertEqual(periods["anomaly"][1][0, 0, 0], 31.)
        self.assertEqual(periods["anomaly"][1][-12, 0, 0], 0.)
        self.assertEqual(info["difference"]["periodA"], [1961, 1990])
        self.assertEqual(info["difference"]["periodB"], [1991, 2020])
        self.assertEqual(info["difference"]["trendYears"], [1961, 2025])

    def test_historical_only_archive_has_no_anomaly_without_recent_reference(self):
        values = np.ones((365, 1, 1), np.float32)
        periods = {key for key, *_ in build._periods(values, {"start": "1961-01-01"})}
        self.assertIn("annual", periods)
        self.assertNotIn("anomaly", periods)

    def test_comparison_rebuild_uses_existing_native_cells_and_preserves_input(self):
        days = (date(2019, 1, 1) - date.fromisoformat(self.meta["start"])).days
        self.daily = np.tile([[[1., 3.]]], (days, 1, 1))
        self.publish()
        original = read.history(self.root, ["A", "B"])
        request = dict(months=[10, 11, 12, 1], periodA=[2009, 2013], periodB=[2014, 2018], trend=[2009, 2018])
        with patch.object(build, "ncss_file") as fetch:
            meta = build.update_periods(self.root, request, lambda **f: None)
            self.assertEqual(meta["difference"]["trendYears"], [2009, 2018])
            self.assertEqual(meta["periods"]["custom"]["count"], 10)
            self.assertEqual(meta["periods"]["confidence"]["unit"], "class")
            self.assertEqual(read.sample(self.root, ["A"], "2009-01-01", "custom", -2.49, 37.01), 123)
            self.assertEqual(read.sample(self.root, ["A"], "2018-01-01", "confidence", -2.49, 37.01), 0)
            with self.assertRaises(ValueError):
                build.update_periods(self.root, dict(request, trend=[2010, 2019]), lambda **f: None)
            self.assertEqual(read.status(self.root)["revision"], meta["revision"])
            new = build.update_periods(self.root, dict(request, months=[6, 7, 8]), lambda **f: None)
            self.assertNotIn("custom", new["periods"])
            self.assertEqual(new["difference"]["totalLayer"], "eco-rain-summer")
            fetch.assert_not_called()
        self.assertEqual(read.history(self.root, ["A", "B"]), original)

    def test_source_extension_reuses_partial_year(self):
        cached = self.target.parent / "pti" / "pr-2008-01-01-2008-02-29.nc"
        cached.parent.mkdir(parents=True)
        cached.touch()
        ranges = []
        def period(root, first, last, y, x, wanted, local_only, pool, files):
            ranges.append((first, last, files))
            return np.zeros(((last - first).days + 1, 1, 1)), 0, len(files)
        with patch.object(build, "_read_period", period):
            start = date(2008, 1, 1)
            data, _, reused = build._read_year(self.root, start, date(2008, 3, 31), [], [], None, True, None)
        self.assertEqual(len(data), 91)
        self.assertEqual(reused, 60)
        self.assertEqual(ranges, [(start, date(2008, 2, 29), [cached]),
                                  (date(2008, 3, 1), date(2008, 3, 31), [])])

    def test_viewer_monthly_and_daily_routing(self):
        body = {"municipalities": ["A", "B"], "rainOnly": True}
        with patch.object(regional_runtime, "ITEMS", {"A": {}, "B": {}}):
            empty = regional_runtime.history(self.root, body)
            self.assertEqual(empty["rainMissing"], ["A", "B"])
            self.assertFalse(empty["series"])
            self.publish()
            rainfall = regional_runtime.history(self.root, body)
            self.assertEqual(rainfall["series"][0]["rainCoverage"], 100)
            self.assertNotIn("coverage", rainfall["series"][0])
            self.assertIn("A", rainfall["municipalities"])
            self.assertEqual(rainfall["rainMissing"], [])
            selected = dict(body, geometry={"type": "Point", "coordinates": [-2.49, 37.01]})
            daily = regional_runtime.history(self.root, selected, True)
            self.assertEqual(daily["start"], "2008-01-01")
            self.assertEqual(daily["series"]["selected"], [1.] * 63)
            with self.assertRaises(ValueError):
                regional_runtime.history(self.root, dict(body, rainOnly=1))
            with self.assertRaises(ValueError):
                regional_runtime.history(self.root, dict(body, geometry={"type": "Point", "coordinates": [0, 1]}))

    def test_vegetation_and_rain_do_not_overwrite_one_anothers_coverage_or_dates(self):
        self.publish()
        vegetation = [{"date": "2008-02-15", "ndvi": .48, "coverage": 42.7},
                      {"date": "2008-03-15", "ndvi": .38, "coverage": 55.8}]
        def fake(root, ids, geometry):
            return {"series": vegetation, "municipalities": {"A": vegetation}, "missing": ["B"]}
        with patch.object(regional_runtime, "ITEMS", {"A": {}, "B": {}}), patch.dict(
                sys.modules, {"regional_stats": SimpleNamespace(history=fake)}):
            result = regional_runtime.history(self.root, {"municipalities": ["A", "B"]})
        self.assertEqual([r["date"] for r in result["series"]], ["2008-01-01", "2008-02-01", "2008-03-01"])
        self.assertNotIn("ndvi", result["series"][0])
        self.assertEqual(result["series"][1]["coverage"], 42.7)
        self.assertEqual(result["series"][1]["rainCoverage"], 100)
        self.assertNotIn("rain", result["series"][2])
        self.assertEqual(result["municipalities"]["A"][1]["rain"], 29)
        self.assertEqual(result["municipalities"]["A"][1]["ndvi"], .48)
        self.assertEqual(result["missing"], ["B"])
        self.assertEqual(result["rainMissing"], [])
        self.assertNotIn("rain", vegetation[0])

    def test_weather_and_analysis_share_mainland_boundary(self):
        from regional_base_weather import _region
        from archive import write_record
        archipelago = self.west.union(box(-3.04, 35.93, -3.03, 35.94))
        write_record(self.root / "regional/municipalities.geojson", {"features": [
            {"properties": {"id": "A", "proposed": True}, "geometry": archipelago.__geo_interface__},
            {"properties": {"id": "B", "proposed": False}, "geometry": self.east.__geo_interface__},
        ]})
        towns = build.mainland_towns(self.root)
        weather, _, lat, lon = _region(self.root, {"ids": ["A"]}, build.STEP)
        self.assertEqual(list(towns), ["A"])
        self.assertTrue(towns["A"].equals(self.west))
        self.assertTrue(towns["A"].equals(weather["A"]))
        y, x = build._grid(towns)
        np.testing.assert_array_equal(y, lat)
        np.testing.assert_array_equal(x, lon)
        self.assertGreater(y.min(), 36.5)

    def test_reuse_skips_offshore_cache_but_rejects_misaligned_grid(self):
        y, x = np.array([37.0125, 36.9875]), np.array([-2.4875])
        target = np.full((1, 2, 1), np.nan)
        covered = np.zeros((2, 1), bool)
        args = (Path("rain.nc"), build.START, build.START, y, x, target, covered)
        def rectangle(lat):
            return None, np.array([lat]), x, np.array([[[4.]]])
        with patch.object(build, "read_subset", side_effect=[
                rectangle(35.9375), rectangle(35.9375), rectangle(37.), rectangle(y[0])]):
            build._load(*args, saved_subset=True)
            self.assertFalse(covered.any())
            with self.assertRaisesRegex(ValueError, "coordinates"):
                build._load(*args)
            with self.assertRaisesRegex(ValueError, "coordinates"):
                build._load(*args, saved_subset=True)
            build._load(*args, saved_subset=True)
            self.assertEqual(target[0, 0, 0], 4)
            self.assertFalse(covered[1, 0])

    def test_missing_blocks_exclude_cached_strips(self):
        cached = np.zeros((4, 9), bool)
        cached[1:3, 2:6] = True
        wanted = np.ones_like(cached)
        wanted[0] = False
        received = np.zeros_like(cached)
        for block in build._gaps(cached, wanted):
            received[block] = True
        self.assertTrue(np.all(~(received & cached)))
        self.assertTrue(np.all((received | cached)[wanted]))
        self.assertFalse(received[0].any())
        with patch("regional_rain_build.ncss_file") as fetch:
            with self.assertRaisesRegex(ValueError, "additional geographic subset"):
                build._download(self.root, build.START, build.START, [37.1], [-2], True)
            fetch.assert_not_called()

    def terrain_fixture(self):
        from geodata import ANALYSIS_CRS
        from pyproj import Transformer
        self.publish()
        region = self.root / "regional"
        feature = {"type": "Feature", "properties": {"id": "B"}, "geometry": self.east.__geo_interface__}
        (region / "municipalities.geojson").write_text(json.dumps({"features": [feature]}))
        grid = next(_grids(self.root, ["B"], None))[1]
        folder = self.root / regional_terrain.ROOT / ("c" * 20)
        folder.mkdir(parents=True)
        (folder / "dem.json").write_text("{}")
        (folder / "terrain.json").write_text(json.dumps({k: grid[k] for k in ("bounds", "width", "height")}))
        (self.root / regional_terrain.INDEX).write_text(json.dumps({"key": folder.name, "revision": "v1"}))
        rows, cols = np.indices(grid["mask"].shape)
        transformer = Transformer.from_crs(ANALYSIS_CRS, 4326, always_xy=True)
        north = _indices(transformer, grid, rows, cols, self.meta["grid"]) == 0
        heights = np.where(north, 500, 300)
        triples = np.stack((heights, np.full_like(heights, 100), np.where(north, 0, 1800)), axis=-1)
        triples.astype("<u2").tofile(folder / "terrain.bin")
        return grid, north

    def test_slope_rainfall_and_daily_comparison_without_satellite_downloads(self):
        self.terrain_fixture()
        result = regional_stats.aggregate(self.root, ["B"], compare=True, missing=["B"])
        self.assertEqual(result["missing"], ["B"])
        self.assertEqual(result["comparison"]["north"]["series"][0]["rain"], 31)
        self.assertEqual(result["comparison"]["south"]["series"][0]["rain"], 93)
        self.assertEqual(result["comparison"]["south"]["municipalities"]["B"][0]["rain"], 93)
        self.assertAlmostEqual(result["series"][0]["rain"], 80.6, delta=.3)
        self.assertEqual(result["comparison"]["north"]["terrain"]["elevation"], 500)
        daily = regional_stats.aggregate(self.root, ["B"], compare=True, daily=True)
        self.assertEqual(daily["series"], {"north": [1.] * 63, "south": [3.] * 63})
        point = {"type": "Point", "coordinates": [-2.46, 37.01]}
        result = regional_stats.aggregate(self.root, ["B"], point, terrain={"directions": [0]}, rain_only=True)
        self.assertEqual(result["cells"], 0)
        self.assertIsNone(result["series"][0]["rain"])
        with self.assertRaises(ValueError):
            regional_stats.aggregate(self.root, ["B"], terrain={"directions": [42]}, rain_only=True)

    def test_filtered_probe_keeps_its_rainfall_cell_across_a_terrain_centre(self):
        self.terrain_fixture()
        # Both points share a north-facing 30 m terrain cell whose centre
        # falls just west of the rainfall grid edge at -2.475 degrees.
        for lon, amount in [(-2.47501, 1.), (-2.47499, 3.)]:
            point = {"type": "Point", "coordinates": [lon, 37.01]}
            result = regional_stats.aggregate(self.root, ["B"], point, terrain={"minElevation": 400}, rain_only=True)
            self.assertEqual(result["terrain"]["elevation"], 500)
            self.assertEqual(result["series"][0]["rain"], 31 * amount)
            self.assertEqual(result["series"][0]["rain"], read.spatial_history(self.root, ["B"], point)["series"][0]["rain"])
            daily = regional_stats.aggregate(self.root, ["B"], point, compare=True, daily=True)
            self.assertEqual(daily["series"]["north"], [amount] * 63)
            self.assertEqual(daily["series"]["south"], [None] * 63)

    def test_filtered_municipality_and_roi_exclude_offshore_terrain(self):
        from archive import write_record
        grid, _ = self.terrain_fixture()
        mainland = regional_stats.aggregate(self.root, ["B"], compare=True, rain_only=True)
        island = box(-3.04, 35.93, -3.03, 35.94)
        combined = self.east.union(island).__geo_interface__
        write_record(self.root / "regional/municipalities.geojson", {"features": [
            {"properties": {"id": "B"}, "geometry": combined}]})
        clipped = next(_grids(self.root, ["B"], None))[1]
        self.assertEqual(clipped["bounds"], grid["bounds"])
        np.testing.assert_array_equal(clipped["mask"], grid["mask"])
        self.assertEqual(regional_stats.aggregate(self.root, ["B"], compare=True, rain_only=True), mainland)
        roi = regional_stats.aggregate(self.root, ["B"], combined, compare=True, rain_only=True)
        self.assertEqual(roi["totalCells"], mainland["totalCells"])
        self.assertEqual(roi["series"], mainland["series"])
        self.assertEqual(list(_grids(self.root, ["B"], island.__geo_interface__)), [])

    def test_terrain_filter_matches_greenness_cells_and_preserves_estimate_flags(self):
        grid, north = self.terrain_fixture()
        source = {"boundary": self.east.__geo_interface__, "layers": [{"frames": [
            {"captured": "2008-01-15", "values": "fixture"}]}]}
        evidence = np.stack((np.where(north, .6, .2), np.where(north, 1, 2), np.zeros_like(north)))
        def image(left, top, width, height, band_list):
            self.assertEqual(band_list, [1, 2, 6])
            return evidence[:, top:top+height, left:left+width]
        obs = nullcontext(SimpleNamespace(ReadAsArray=image))
        with patch.object(regional_runtime, "ITEMS", {"B": {}}), patch.object(
                regional_stats, "read_manifest", return_value=source), patch(
                "ndvi_monthly.approved_grid", return_value=grid), patch(
                "ndvi_observations.open_local", return_value=obs):
            result = regional_stats.aggregate(self.root, ["B"], compare=True)
            sides = result["comparison"]
            n, s = (sides[side]["series"][0] for side in ("north", "south"))
            self.assertEqual(n["ndvi"], .6)
            self.assertEqual(n["coverage"], 100)
            self.assertEqual(n["rain"], 31)
            self.assertIsNone(s["ndvi"])
            self.assertEqual(s["includingEstimates"], .2)
            self.assertEqual(s["coverage"], 0)
            self.assertEqual(s["rainCoverage"], 100)
            self.assertEqual(s["rain"], 93)
            self.assertEqual(sides["south"]["municipalities"]["B"][0], s)
            self.assertEqual(n["cells"] + s["cells"], result["totalCells"])
            single = regional_stats.aggregate(self.root, ["B"], terrain={"minElevation": 400})
            self.assertEqual(single["cells"], n["cells"])
            self.assertEqual(single["series"][0], n)

    def test_api_routes_filtered_history_and_invalidates_on_terrain_change(self):
        self.terrain_fixture()
        body = {"municipalities": ["B"], "compare": True, "terrain": {"minSlope": 5}}
        def fake(root, mode, args):
            self.assertEqual(mode, "regional-history")
            return regional_stats.aggregate(root, **args)
        with patch.object(regional_runtime, "ITEMS", {"B": {}}), patch("eco_api.worker", side_effect=fake) as worker:
            data = regional_runtime.history(self.root, body)
            self.assertEqual(data["comparison"]["north"]["series"][0]["rain"], 31)
            self.assertEqual(regional_runtime.history(self.root, body), data)
            self.assertEqual(worker.call_count, 1)
            file = self.root / regional_terrain.INDEX
            file.write_text(file.read_text().replace("v1", "v2"))
            self.assertEqual(regional_runtime.history(self.root, body), data)
            self.assertEqual(worker.call_count, 2)
            daily = regional_runtime.history(self.root, body, daily=True)
            self.assertEqual(daily["series"]["south"], [3.] * 63)
            with self.assertRaises(ValueError):
                regional_runtime.history(self.root, dict(body, compare="yes"))


if __name__ == "__main__":
    unittest.main()
