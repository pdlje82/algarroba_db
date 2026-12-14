"""Spatial sampling checks for the ecology inspector and fire summaries."""
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from osgeo import gdal, ogr
    import eco_inspect as inspector
    from geodata import make_raster, transform_geometry
except ImportError as error:
    raise unittest.SkipTest("QGIS Python and GDAL required.") from error


class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / "values").mkdir()
        self.grid = {"mask": np.ones((4, 4), dtype=bool), "width": 4, "height": 4,
                     "bounds": (540000, 4080000, 540120, 4080120)}

    def file(self, values):
        ds = make_raster(self.grid["bounds"], np.asarray(values, np.float32))
        path = self.root / "values/test.tif"
        with gdal.Translate(str(path), ds, format="GTiff"):
            pass
        return {"values": {"path": "values/test.tif"}, "captured": "2021-12-31"}

    def test_precise_point_and_invalid_geometries(self):
        point = ogr.Geometry(ogr.wkbPoint)
        point.AddPoint_2D(540012, 4080116)
        pair = transform_geometry(point, 25830, 4326)
        query = {"type": "Point", "coordinates": [pair.GetX(), pair.GetY()]}
        indices, position = inspector._selection(query, self.grid)
        self.assertEqual(list(indices), [0])
        samples = {"point": inspector.Samples(self.grid, indices, position)}
        frame = self.file(np.arange(144).reshape(12, 12))
        _, date, result = inspector._sample_frame(self.root, self.grid, samples, "eco-height", frame)
        self.assertEqual(date, "2021-12")
        self.assertEqual(result["point"], 1)
        self.grid["mask"][0, 0] = False
        for invalid in [query, {"type": "Point", "coordinates": [float("nan"), 37]},
                        {"type": "Polygon", "coordinates": [[[-2, 37], [-2.5, 37], [-2.5, 36.5]]]},
                        {"type": "LineString", "coordinates": [[-2, 37], [-2.5, 37]]}]:
            with self.assertRaises(ValueError):
                inspector._selection(invalid, self.grid)

    def test_fine_grid_uses_all_nine_samples_and_excludes_missing_cells(self):
        frame = self.file(np.arange(144).reshape(12, 12))
        samples = {"a": inspector.Samples(self.grid, np.array([0])),
                   "b": inspector.Samples(self.grid, np.array([15]))}
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "eco-height", frame)
        self.assertEqual(result, {"a": 13, "b": 130})
        data = np.full((12, 12), -9999, np.float32)
        data[1, 0] = 4
        frame = self.file(data)
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "eco-height", frame)
        self.assertEqual(result, {"a": 4, "b": None})

    def test_rain_is_area_weighted(self):
        frame = self.file([[4, 20], [3, 10]])
        samples = {"a": inspector.Samples(self.grid, np.array([0, 1, 4, 2]))}
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "eco-rain", frame)
        self.assertEqual(result["a"], 8)

    def test_gaps_and_uncalibrated_months_do_not_count_as_observations(self):
        arr = np.zeros((6, 4, 4), np.float32)
        arr[0, 0] = [.1, .2, .3, .4]
        arr[1, 0] = [1, 2, 3, 1]
        arr[5, 0] = [4, 4, 4, inspector.UNCALIBRATED]
        frame = self.file(arr)
        samples = {"a": inspector.Samples(self.grid, np.arange(4))}
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "ndvi-monthly-fused", frame)
        self.assertEqual(result["a"], {"ndvi": .1, "includingEstimates": .2, "coverage": 25})

    def filtered_fixture(self):
        # Four burned cells (N, NW, S, flat), two paired controls beyond the footprint.
        terrain = np.tile(np.array([[200, 30, 0]], dtype="<u2"), (16, 1))
        terrain[:3] = [[200, 130, 0], [300, 240, 3150], [500, 300, 1800]]
        self.enterContext(patch.object(inspector.terrain_grid, "prepare", return_value={"revision": "terrain"}))
        self.enterContext(patch.object(inspector.terrain_grid, "load", return_value=terrain))
        self.enterContext(patch.object(inspector, "approved_grid", return_value=self.grid))
        base = {"boundary": "approved", "revision": "test"}
        def save(key, array, year, **extra):
            path = f"values/{key}-{year}.tif"
            with gdal.Translate(str(self.root / path), make_raster(self.grid["bounds"], array.astype(np.float32)),
                                format="GTiff"):
                pass
            return {"values": {"path": path}, "captured": f"{year}-07-01", **extra}

        bands = np.zeros((6, 4, 4))
        bands[1] = 1
        bands[0, 0] = [.4, .6, .8, .2]
        bands[0, 1, :2] = [.5, .3]
        frames = [save("obs", bands, year) for year in range(2016, 2020)]
        bands[0, 0] /= 2
        bands[0, 1, 1] = .4
        frames.append(save("obs", bands, 2020))
        monthly = {**base, "layers": [{"id": "ndvi-monthly-fused", "frames": frames}]}
        self.enterContext(patch.object(inspector, "read_manifest", return_value=monthly))
        file = inspector.DATA / "fire.npz"
        (self.root / file).parent.mkdir(parents=True)
        np.savez(self.root / file, burned=np.arange(4), matched=np.arange(3), control=np.array([4, 4, 5]))
        event = {"name": "Fire", "masks": file.as_posix(), "start": "2019-07-14", "notes": [], "pilot": True}
        rain = save("rain", np.array([[10, 30], [40, 50]]), 2020)
        values = np.arange(16).reshape(4, 4)
        score = save("score", values.repeat(3, axis=0).repeat(3, axis=1), 2020)
        recovery = save("recovery", values, 2020, fireId="fire")
        wrong = save("other", values + 100, 2020, fireId="another")
        sources = {
            "dynamics": {**base, "fires": {"fire": event}, "sourceRevision": "test",
                         "layers": [{"id": "eco-recovery", "frames": [recovery, wrong]}]},
            "rain": {**base, "layers": [{"id": "eco-rain", "frames": [rain]}]},
            "trees": {**base, "layers": [{"id": "eco-score", "frames": [score]}]},
        }
        self.enterContext(patch.object(inspector, "product", side_effect=lambda r, key: sources.get(key, {})))
        return sources

    def test_fire_terrain_filter_retains_pairs_and_recomputes_recovery_and_rain(self):
        self.filtered_fixture()
        result = inspector.inspect(self.root, fire_id="fire", terrain={"directions": [8]}, compare=True)
        self.assertEqual((result["cells"], result["totalCells"]), (4, 4))
        north, south = (result["comparison"][k] for k in ("north", "south"))
        self.assertEqual((north["cells"], north["matchedCells"], north["controlCells"]), (2, 2, 1))
        self.assertIsNone(north["series"][-2]["ndvi"])
        self.assertIsNone(north["series"][-2]["recovery"])
        self.assertEqual(north["series"][-1]["recovery"], 50)
        self.assertEqual(south["series"][-1]["recovery"], 44.44)
        self.assertEqual(north["series"][-1]["rain"], 10)
        self.assertEqual(south["series"][-1]["rain"], 30)
        self.assertEqual(north["years"][0]["values"], {"eco-score": .5, "eco-recovery": .5})
        self.assertEqual(south["terrain"]["aspect"], 180)
        flat = inspector.inspect(self.root, fire_id="fire", terrain={"directions": [8]})
        self.assertEqual((flat["cells"], flat["matchedCells"]), (1, 0))
        self.assertIsNone(flat["series"][-1].get("recovery"))

    def test_whole_region_and_saved_polygon_filters_are_consistent(self):
        self.filtered_fixture()
        north = inspector.inspect(self.root, terrain={"directions": [7, 0, 1]})
        self.assertEqual((north["cells"], north["totalCells"]), (2, 16))
        self.assertEqual(north["years"][0]["values"], {"eco-score": .5})
        coords = []
        for x, y in ((540000, 4080120), (540120, 4080120), (540120, 4080090), (540000, 4080090), (540000, 4080120)):
            pt = ogr.Geometry(ogr.wkbPoint)
            pt.AddPoint_2D(x, y)
            location = transform_geometry(pt, 25830, 4326)
            coords.append([location.GetX(), location.GetY()])
        site = {"type": "Polygon", "coordinates": [coords]}
        result = inspector.inspect(self.root, site, terrain={"minSlope": 5, "maxElevation": 300}, compare=True)
        self.assertEqual((result["cells"], result["totalCells"]), (2, 4))
        self.assertEqual(result["series"], north["series"])
        self.assertEqual(result["comparison"]["south"]["series"], [])
        self.assertEqual(result["comparison"]["south"]["cells"], 0)
        with patch.object(inspector, "_records", side_effect=AssertionError("Empty filter must skip rasters")):
            empty = inspector.inspect(self.root, site, terrain={"directions": [2]})
        self.assertEqual((empty["cells"], empty["years"]), (0, []))

    def test_stale_wildfires_cannot_be_combined_with_new_monthly_data(self):
        sources = self.filtered_fixture()
        sources["dynamics"]["sourceRevision"] = "previous"
        with self.assertRaisesRegex(ValueError, "Update vegetation"):
            inspector.inspect(self.root, fire_id="fire", compare=True)

    def test_comparison_cache_reuses_directional_results_and_tracks_rain_observations(self):
        grid = {"width": 80, "height": 80, "mask": np.ones((80, 80), bool)}
        terrain = np.tile(np.array([[200, 190, 0], [300, 180, 1800]], dtype="<u2"), (3200, 1))
        meta = {"revision": "terrain", "totalCells": len(terrain), "cells": len(terrain)}
        (self.root / inspector.DATA).mkdir(parents=True)
        (self.root / inspector.terrain_grid.META).touch()
        self.enterContext(patch.object(inspector.terrain_grid, "prepare", return_value=meta))
        self.enterContext(patch.object(inspector.terrain_grid, "load", return_value=terrain))
        self.enterContext(patch.object(inspector, "approved_grid", return_value=grid))
        self.enterContext(patch.object(inspector, "read_manifest", return_value={"revision": "m", "boundary": "a"}))
        monthly = {"asset": "monthly", "captured": "2021-01-01"}
        trend = {"asset": "trend", "captured": "2021-01-01"}
        rain = {"boundary": "a", "revision": "rain", "layers": [
            {"id": "eco-rain", "frames": [monthly]}, {"id": "eco-rain-trend", "frames": [trend]}]}
        self.enterContext(patch.object(inspector, "product", side_effect=lambda r, k: rain if k == "rain" else {}))
        scan = self.enterContext(patch.object(inspector, "_records", return_value=({}, {}, {})))
        data = inspector.inspect(self.root, compare=True)
        trend["asset"] = "new trend"
        rain["revision"] = "new"
        for k, dirs in [("north", [7, 0, 1]), ("south", [3, 4, 5])]:
            result = inspector.inspect(self.root, terrain={"directions": dirs})
            self.assertEqual(result, data["comparison"][k])
            self.assertEqual(result["cells"], 3200)
        self.assertNotIn("comparison", inspector.inspect(self.root))
        scan.assert_called_once()
        monthly["asset"] = "updated rainfall"
        inspector.inspect(self.root)
        self.assertEqual(scan.call_count, 2)

    def test_fire_masks_must_belong_to_local_analysis_and_fit_grid(self):
        source = self.root / inspector.DATA
        source.mkdir(parents=True)
        for filename, indices in (("bad.npz", [-1]), ("too-large.npz", [16]), ("../other.npz", [1])):
            path = source / filename
            np.savez(path, burned=np.array(indices))
            mock = {"fires": {"test": {"masks": path.relative_to(self.root).as_posix()}}}
            with self.assertRaises(ValueError):
                inspector._fire_samples(self.root, self.grid, mock)
