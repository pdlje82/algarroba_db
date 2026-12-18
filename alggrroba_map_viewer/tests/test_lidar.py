"""Synthetic terrain and isolated files only, with no Plantabosques hints."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from lidar_hydrology import accumulate, route, screen, terrain
import lidar_local as local

try:
    from osgeo import gdal
    import lidar_worker as worker
except ImportError:
    gdal = None


class Hydrology(unittest.TestCase):
    def test_fill_and_flow(self):
        z = np.full((15, 15), 8., np.float32)
        z[5:10, 5:10] = 4
        z[0, 0] = np.nan
        z[0, 7] = 3
        original = z.copy()
        filled, flow, edge = route(z)
        np.testing.assert_equal(z, original)
        self.assertEqual(filled[7, 7], 8)
        self.assertEqual(flow[0, 0], 255)
        area, cut, _, _ = accumulate(flow, edge)
        self.assertAlmostEqual(area[flow == 8].sum(), 224*.25)
        self.assertTrue(cut[1, 1])

    def test_routing_diagonal_distance_and_edge_contamination(self):
        z = np.full((7, 7), 5., np.float32)
        z[3, 3:] = [4, 3, 2, 1]
        z[4, 4] = 2.8
        _, f, edge = route(z)
        self.assertEqual(f[3, 3], 0)  # 1 > 1.2/sqrt(2)
        f = np.array([[1, 2, 3], [0, 2, 4], [8, 8, 8]], np.uint8)
        edge = np.zeros_like(f, bool)
        edge[0, 0] = True
        area, cut, *_ = accumulate(f, edge)
        self.assertEqual(area[2, 1], 7*.25)
        self.assertTrue(cut[2, 1])
        self.assertFalse(cut[2, 0])
        with self.assertRaisesRegex(ValueError, "cycle"):
            accumulate(np.array([[0, 4]], np.uint8), np.zeros((1, 2), bool))

    def test_step_detection_has_negative_control(self):
        r, c = np.mgrid[:180, :81]
        bed = (300-r*.035+abs(c-40)*.12).astype("f")
        def candidates(z):
            _, flow, edge = route(z)
            area, cut, dest, trunk = accumulate(flow, edge)
            return screen(z, np.ones_like(z, bool), area, cut, dest, trunk)
        self.assertEqual(candidates(bed), [])
        stepped = bed.copy()
        stepped[90:] -= 1.3
        stepped[125:] -= 1.1
        hits = candidates(stepped)
        for centre in (90, 125):
            group = [h for h in hits if abs(h["i"]//81-centre) <= 2 and abs(h["i"]%81-40) <= 1]
            self.assertEqual(len(group), 1)
            self.assertTrue(group[0]["terms"][-1])
            self.assertGreater(group[0]["score"], 70)

    def test_no_artificial_gradients_on_plane(self):
        z = np.full((51, 51), 500., dtype="f")
        z[:3] = np.nan
        layers = dict(terrain(z))
        self.assertAlmostEqual(layers["slope"][25, 25], 0)
        self.assertAlmostEqual(layers["relief"][25, 25], 0, places=3)
        self.assertAlmostEqual(layers["curvature"][25, 25], 0)
        self.assertTrue(np.isnan(layers["curvature"][0, 25]))


class LocalFiles(unittest.TestCase):
    @unittest.skipUnless(gdal, "Requires QGIS")
    def test_grid_size_exact_limits_and_small_excess(self):
        worker.check_grid_size(3000, 3000)
        worker.check_grid_size(4096, 2000)
        worker.check_grid_size(2000, 4096)
        with self.assertRaises(worker.GridSizeError) as caught:
            worker.check_grid_size(3002, 3000)
        message = str(caught.exception)
        self.assertIn("9,006,000 / 9,000,000 cells", message)
        self.assertIn("6,000 cells over (<0.1%)", message)
        self.assertEqual(message.count("within limit"), 2)
        self.assertIn("under 1,200 m wide before margins", message)

    @unittest.skipUnless(gdal, "Requires QGIS")
    def test_grid_size_checks_each_axis_even_below_cell_limit(self):
        for w, h, axis, direction in [(4098, 2000, "Width", "wide"), (2000, 4098, "Height", "high")]:
            with self.subTest(w=w, h=h), self.assertRaises(worker.GridSizeError) as caught:
                worker.check_grid_size(w, h)
            message = str(caught.exception)
            self.assertIn("8,196,000 / 9,000,000 cells · within limit", message)
            self.assertRegex(message, axis + r".*2,049 / 2,048 m · 1 m over")
            self.assertEqual(message.count("within limit"), 2)
            self.assertIn(f"under 1,748 m {direction} before margins", message)

    @unittest.skipUnless(gdal, "Requires QGIS")
    def test_oversized_plan_reports_all_limits_before_opening_sheets(self):
        from eco_worker import execute
        # A near-square region in survey metres. The fractional edges round
        # outwards before the drainage margin is added.
        to_map = worker.osr.CoordinateTransformation(worker.crs(25830), worker.crs(4326))
        ring = [to_map.TransformPoint(x, y)[:2] for x, y in (
            (501100.2, 4085000.2), (504163.8, 4085000.2), (504163.8, 4087963.8),
            (501100.2, 4087963.8), (501100.2, 4085000.2))]
        task = {"geometry": {"type": "Polygon", "coordinates": [ring]}}
        with patch.object(worker, "_sources") as sources, patch.object(worker.gdal, "GetDriverByName") as raster:
            error = execute(Path("."), "lidar-plan", task)["error"]
            sources.assert_not_called()
            raster.assert_not_called()
        self.assertIn("150 m on each side", error)
        self.assertIn("43,920,384 / 9,000,000 cells · 34,920,384 cells over (388.0%)", error)
        self.assertIn("3,364 / 2,048 m · 1,316 m over (64.3%)", error)
        self.assertIn("3,264 / 2,048 m · 1,216 m over (59.4%)", error)
        self.assertIn("under 1,200 m wide and high", error)

    def test_only_fixed_products_and_recorded_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = "a"*24
            trial = root/local.BASE/key
            trial.mkdir(parents=True)
            data = dict(key=key, i=6, note="check", label="Natural step")
            with self.assertRaises(ValueError):
                local.asset(root, "/api/eco/lidar/"+key+"/height.tif")
            (trial/"report.json").write_text(json.dumps({"hits":[{"i":6}]}))
            local.request(root, "lidar-review", data)
            self.assertEqual(local.request(root, "lidar-reviews", {"key":key})["6"]["note"], "check")
            for changes in ({"key": "../escape"}, {"i":7}, {"photo":"bad image"}, {"note":"*"*501}):
                with self.assertRaises(ValueError):
                    local.request(root, "lidar-review", data | changes)
            with self.assertRaises(ValueError):
                local.asset(root, "/api/eco/lidar/"+key+"/../../map-notes.geojson")

    @unittest.skipUnless(gdal, "Requires QGIS")
    def test_native_mosaic_gap_and_grid_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            transform = (501100, .5, 0, 4085000, 0, -.5)
            files = {}
            for j in (0, 1):
                file = folder / ("sheet%d.tif" % j)
                shifted = (transform[0]+j*4, *transform[1:])
                worker.save(folder, file.stem, np.full((10, 10), 200.+j, np.float32), shifted)
                files[file.name] = file
            z = worker._load(transform, (11, 18), files, True)
            self.assertEqual(z[0, 8], 200)
            self.assertEqual(z[0, 10], 201)
            self.assertTrue(np.isnan(z[10]).all())
            self.assertEqual(np.isfinite(z).sum(), 180)
            with self.assertRaisesRegex(ValueError, "smaller"):
                worker.grid(dict(type="Polygon", coordinates=[[[-3, 37], [-2.9,37], [-3,37.1], [-3,37]]]))

    @unittest.skipUnless(gdal, "Requires QGIS")
    def test_stale_estimate_and_interrupted_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root/local.BASE
            base.mkdir(parents=True)
            task = dict(key="a"*24, covered=1)
            with patch.object(worker, "_plan", return_value=(dict(key="b"*24), None, None, None)):
                with self.assertRaisesRegex(ValueError, "changed"):
                    worker.build(root, task)
            (base/"job.json").write_text(json.dumps({"state":"running","key":task["key"]}))
            self.assertEqual(local.request(root,"lidar-status",{})["state"], "failed")
            self.assertFalse((base/task["key"]/"report.json").exists())
