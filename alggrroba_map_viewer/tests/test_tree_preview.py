"""Tree inputs for the model editor, using isolated archives and no downloads."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from archive import ArchiveWriter
import eco_pixels
import eco_tree_preview as preview
import tree_vegetation
from server import MapServer

try:
    import numpy as np
    from osgeo import osr
    from geodata import NODATA, crs, keep_values, make_raster
    from ndvi_monthly import approved_grid
    import regional_tree_inputs as inputs
except ImportError:
    np = None


class TreePreviewRequests(unittest.TestCase):
    def test_only_accepts_local_protected_locations(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        server = self.enterContext(MapServer(0, root, root))
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"

        def post(body, code, token=True):
            headers = {"Origin": origin, "Content-Type": "application/json"}
            if token:
                headers["X-Map-Import-Token"] = server.import_token
            data = json.dumps(body).encode() if token else b""
            req = Request(origin + "/api/eco/tree-preview", data=data, headers=headers)
            try:
                response = urlopen(req, timeout=4)
            except HTTPError as error:
                response = error
            with response:
                self.assertEqual(response.status, code)
                return json.load(response)

        request = {"year": 2020, "point": [-2.7, 37.]}
        with patch.object(eco_pixels, "_request", return_value={"inputs": {}}) as read:
            post(request, 403, token=False)
            for updates in ({"year": True}, {"year": "2020"}, {"point": [0, None]}, {"point": [0, float("nan")]},
                            {"point": [0, -180]}, {"point": [True, 37.]}, {"point": []}, {"path": "../data.tif"},
                            {"bounds": [-3., 36., -2., 37.]}, {"width": 50000}):
                post(dict(request, **updates), 400)
            for bounds in (None, [-2., 36., -3., 37.], [-3., 36., -2., 36.], [-3, 37., -2.]):
                post(dict(year=2020, bounds=bounds), 400)
            read.assert_not_called()
            self.assertEqual(post(request, 200), {"inputs": {}})
            read.assert_called_once_with("tree-preview", str(root), request)


@unittest.skipIf(np is None, "Run the raster tests with QGIS Python.")
class TreePreviewGrids(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.shape = {"type": "Polygon", "coordinates": [[
            [-2.801, 36.9], [-2.8, 36.9], [-2.8, 36.901], [-2.801, 36.901], [-2.801, 36.9],
        ]]}
        self.base = dict(title="Andarax", bounds=[-2.801, 36.9, -2.8, 36.901], boundary=self.shape,
                         start="2017-01-01", end="2020-12-31", coverage=[], revision="sample")
        self.grid = approved_grid(self.base)
        height, width = self.grid["mask"].shape
        self.fine = np.arange(height*width*9, dtype=np.float32).reshape(height*3, width*3) % 80
        self.coarse = np.arange(height*width, dtype=np.float32).reshape(height, width) / 100
        self.west, _, _, self.north = self.grid["bounds"]
        self.to_map = osr.CoordinateTransformation(crs(25830), crs(4326))
        self.to_grid = eco_pixels._projection(25830)
        self.publish("andarax.sqlite", {})
        self.publish("andarax.eco.sqlite", {"summer": np.stack([self.coarse, self.coarse + .5])})
        self.publish("andarax.eco-structure.sqlite", {"canopy": self.fine, "height": self.fine / 10})

    def publish(self, name, maps):
        target = self.root / name
        entries = []
        with ArchiveWriter(target) as writer:
            for key, values in maps.items():
                spec = keep_values(target, key, make_raster(self.grid["bounds"], values))
                with writer.write_asset(key, {}, allow_empty=True):
                    pass
                entries.append({"id": "eco-" + key, "frames": [
                    {"captured": "2020-07-01", "asset": key, "values": spec}]})
            if not entries:
                entries.append({"id": "test", "frames": []})
            writer.publish(dict(self.base, base=entries[0]["id"], layers=entries))

    def sample(self, year=2020, **kwargs):
        result = preview.sample(self.root, {"year": year, **kwargs}, self.to_grid, eco_pixels._stamp)
        json.dumps(result, allow_nan=False)
        return result

    def test_original_grid_first_band_exact_dates_no_extrapolation(self):
        for row, col in [(4, 4), (5, 5), (6, 6)]:
            lon, lat, _ = self.to_map.TransformPoint(self.west + col*10 + 5, self.north - row*10 - 5)
            data = self.sample(point=[lon, lat])
            self.assertEqual(data["scope"], "original")
            self.assertEqual(data["inputs"]["canopy"][0], self.fine[row, col])
            self.assertEqual(data["inputs"]["summer"][0], self.coarse[row//3, col//3])
        self.assertEqual(self.sample(2019, point=[lon, lat])["inputs"], {})
        self.assertEqual(self.sample(point=[-1.0, 37])["inputs"], {})
        self.assertEqual(self.sample(bounds=[-1, 36, 0, 37])["inputs"], {})

    def test_preview_centres_match_exact_point_queries(self):
        image = self.sample(bounds=[-7, 35, -1, 39])
        self.assertEqual(image["bounds"], self.base["bounds"])
        west, south, east, north = image["bounds"]
        w, h = image["width"], image["height"]
        self.assertGreater(w*h, 1)
        for i in (0, (w*h)//2, w*h - 1):
            p = [west + (east-west)*(i % w+.5)/w, north - (north-south)*(i // w+.5)/h]
            point = self.sample(point=p)
            for key, cells in image["inputs"].items():
                self.assertEqual(len(cells), w*h)
                self.assertEqual(cells[i], point["inputs"][key][0])
        box = [-3.1, 36.8, -2.4, 37.1]
        big, _ = preview._locations({"year": 2020, "bounds": box}, box, self.to_grid)
        self.assertLessEqual(big["width"], 200)
        self.assertLessEqual(big["height"], 120)

    def test_regional_survey_fill_keeps_original_and_matches_every_rebuild_cell(self):
        region = self.root / "regional"
        shared = self.root / inputs.SHARED
        shared.mkdir(parents=True)
        shape = dict(self.shape)
        shape["coordinates"] = [[[-2.802, 36.899], [-2.799, 36.899], [-2.799, 36.902],
                                  [-2.802, 36.902], [-2.802, 36.899]]]
        feature = {"type": "Feature", "properties": {"proposed": True}, "geometry": shape}
        (region / "municipalities.geojson").write_text(json.dumps({"features": [feature]}))
        bounds, _ = inputs.footprint(self.root)
        w, s, e, n = bounds
        height = np.full(((n-s)//10, (e-w)//10), 66, dtype=np.float32)
        from eco_structure_crops import save_tif
        save_tif(shared / "height-2020.tif", bounds, height, "LiDAR", "m")
        first = inputs.source_list(self.root, 2020)
        viewport = [-2.803, 36.898, -2.798, 36.903]
        old = self.sample(bounds=viewport)
        with patch.object(inputs, "sample_points", side_effect=AssertionError("Viewport should be reused")):
            self.assertEqual(self.sample(bounds=viewport), old)
        save_tif(shared / "canopy/2020" / f"{w}-{s}-{e}-{n}.tif", bounds, height, "Cover", "%")
        new = self.sample(bounds=viewport)
        self.assertLess(new["inputs"]["canopy"].count(None), old["inputs"]["canopy"].count(None))
        sources = inputs.source_list(self.root, 2020)
        self.assertNotEqual(first["revision"], sources["revision"])
        self.assertEqual(self.sample(bounds=self.base["bounds"])["scope"], "regional")
        self.assertEqual(self.sample(2014, bounds=self.base["bounds"])["scope"], "original")
        dense = inputs.read_window(sources, bounds)
        x, y = np.meshgrid(np.arange(w+5, e, 10), np.arange(n-5, s, -10))
        sparse = inputs.sample_points(sources, np.column_stack((x.ravel(), y.ravel())))
        for key in dense:
            np.testing.assert_array_equal(dense[key].ravel(), sparse[key])
        self.assertTrue(np.isnan(dense["height"]).any())
        self.assertTrue((dense["height"] == 66).any())
        self.assertTrue((dense["height"] < 10).any())
        self.assertNotIn("height", inputs.source_list(self.root, 2019)["inputs"])

    def test_stability_uses_annual_observations_and_fire_exclusions(self):
        db = self.root / "block.sqlite"
        records = []
        for offset in range(3):
            values = np.stack((self.coarse + offset*.1, self.coarse))
            spec = keep_values(db, f"annual-{offset}", make_raster(self.grid["bounds"], values))
            records.append(("eco-annual", {}, {"captured": f"{2018 + offset}-12-31", "values": spec}, db, {}, {}))
        median = self.coarse.copy()
        median[1, 1] = NODATA
        spec = keep_values(db, "median", make_raster(self.grid["bounds"], median))
        records.append(("eco-median", {}, {"captured": "2020-12-31", "values": spec}, db, {}, {}))
        with patch.object(tree_vegetation, "_published", return_value=records):
            patches = tree_vegetation._vegetation(self.root, "fixture", "fires")[2020]["stability"]
        self.assertEqual(len(patches), 1)
        values = inputs._read(patches[0], np.array([self.west+30, self.west+60]), np.array([self.north-30]*2))
        self.assertTrue(np.isnan(values[0]))
        self.assertAlmostEqual(values[1], np.std([0, .1, .2]), places=6)

    def test_manifest_must_reference_a_local_value_file(self):
        with self.assertRaises(ValueError):
            inputs._published_patch(self.root, {"values": {"path": "../outside.tif"}})
