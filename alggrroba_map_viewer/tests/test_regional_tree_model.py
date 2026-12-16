"""Exercise full regional tree publication against tiny local fixtures."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from osgeo import gdal, osr
    from eco_structure_crops import save_tif
    from geodata import NODATA, crs, keep_values, lonlat_bounds, make_raster, rectangle, transform_geometry
    from ndvi_monthly import approved_grid
    import regional_tree_model as model
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with GDAL required.") from error

from archive import ArchiveWriter, read_manifest, readonly, write_record
import eco_api as api
import eco_pixels
import eco_trees
from server import Handler


def polygon(bounds):
    return json.loads(transform_geometry(rectangle(bounds), 25830, 4326).ExportToJson())


class RegionalTreeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        b = (500012, 4099802, 500608, 4100398)
        self.base = dict(boundary=polygon(b), bounds=lonlat_bounds(b), title="Local", revision="core",
                         start="2019-01-01", end="2020-12-31", coverage=[], fires={})
        self.grid = approved_grid(self.base)
        self.cache = self.root / "regional/structure/shared"
        self.cache.mkdir(parents=True)
        self.enterContext(patch("eco_structure_survey.second_height", side_effect=AssertionError("Must stay offline")))
        self.enterContext(patch("eco_structure_crops._range", side_effect=AssertionError("Must stay offline")))
        self.enterContext(patch.object(model, "WINDOW", 54))
        self.target = self.root / api.PRODUCTS["trees"]
        self.weights = {**dict.fromkeys(api.DEFAULTS, 0), "canopy": 60, "height": 40}
        self.area = (500010, 4099800, 501210, 4100400)
        town = {"geometry": polygon(self.area), "properties": {"proposed": True, "id": "test"}}
        write_record(self.root / "regional/municipalities.geojson", {"features": [town]})
        self.archive("andarax.sqlite", {"map": {}})
        self.archive(api.PRODUCTS["dynamics"], {"summer": {2020: .55}})
        self.archive(api.PRODUCTS["structure"], {"canopy": {2019: 25, 2020: 25}})
        save_tif(self.cache / "height-2020.tif", self.area, np.full((60, 120), 6, np.float32), "Height", "m")
        ext = np.full((60, 120), 50, np.float32)
        ext[:, :60] = NODATA
        self.strip = self.cache / "canopy/2020/500010-4099800-501210-4100400.tif"
        save_tif(self.strip, self.area, ext, "Canopy", "%")

    def archive(self, name, maps):
        with ArchiveWriter(self.root / name) as writer:
            layers = []
            for key, values in maps.items():
                frames = []
                for year, value in values.items():
                    asset = f"eco-{key}-{year}"
                    h, w = self.grid["mask"].shape
                    shape = (h * 3, w * 3) if key == "canopy" else (h, w)
                    ds = make_raster(self.grid["bounds"], np.full(shape, value, np.float32))
                    frame = dict(asset=asset, captured=f"{year}-07-01", year=year, values=keep_values(writer.target, asset, ds))
                    with writer.write_asset(asset, frame, allow_empty=True):
                        pass
                    frames.append(frame)
                layers.append(dict(id="eco-" + key, frames=frames, title=key))
            writer.publish(dict(self.base, base=layers[0]["id"], layers=layers))

    def test_first_survey_expands_2014_after_download_without_inventing_zeroes_or_canopy(self):
        from regional_tree_inputs import source_list, sample_points
        from regional_survey_status import MOSAIC
        import historical_tree

        self.assertEqual(source_list(self.root, 2014)["scope"], "original")
        previous = historical_tree.revision(self.root)
        first = np.full((60, 120), 3.5, np.float32)
        first[:, :60] = NODATA
        save_tif(self.root / MOSAIC, self.area, first, "Height", "m")
        self.assertNotEqual(historical_tree.revision(self.root), previous)
        self.assertIn(2014, historical_tree.available_years(self.root))
        history = historical_tree._index(self.root, (2014,))[2014]["fine"]
        sources = source_list(self.root, 2014)
        self.assertEqual(sources["scope"], "regional")
        self.assertNotIn("canopy", sources["inputs"])
        for grid in (sources, history):
            samples = sample_points(grid, np.array([[500055, 4100205], [500905, 4100205]]))
            np.testing.assert_allclose(samples["height"], [np.nan, 3.5])
        eco_trees.build(self.root, self.weights, Mock())
        layers = read_manifest(self.target)["regionalTree"]["layers"]
        rows = {item["id"]: f for item in layers for f in item["frames"] if f["year"] == 2014}
        self.assertEqual(rows["eco-height"]["periodEnd"], "2015-01-31")
        self.assertIn("IGN", rows["eco-height"]["dataSource"])
        self.assertEqual(rows["eco-score"]["coverage"], 50)
        self.assertEqual(rows["eco-score"]["treeCoverage"], {"height": 50})
        with gdal.Open(str(self.root / rows["eco-score"]["values"]["path"])) as ds:
            np.testing.assert_allclose(ds.ReadAsArray()[15, [4, 89]], [NODATA, 50])
        eco_trees.build(self.root, self.weights, Mock(), require_all=True)
        scores = next(item for item in read_manifest(self.target)["regionalTree"]["layers"]
                      if item["id"] == "eco-score")
        self.assertNotIn(2014, [f["year"] for f in scores["frames"]])

    def test_explicit_calculation_is_local_and_the_same_values_drive_map_probe_and_export(self):
        options = dict(jobs=["trees"], weights=self.weights, requireAll=True)
        with patch("eco_api.shutil.disk_usage") as disk:
            disk.return_value.free = 50_000_000_000
            plan = api.preview(self.root, options)
        self.assertTrue(plan["treeRegional"])
        self.assertEqual(plan["treeYears"], [2020])
        self.assertEqual(plan["downloadBytes"], 0)
        eco_trees.build(self.root, self.weights, Mock(), require_all=True)
        record = read_manifest(self.target)
        # No original cell has height. The combined survey does, on both sides.
        self.assertFalse(next(l["frames"] for l in record["layers"] if l["id"] == "eco-score"))
        merged = dict(self.base, layers=[])
        api.attach(self.root, merged)
        self.assertTrue(merged["eco"]["treeRegional"])
        layers = {l["id"]: l["frames"] for l in merged["layers"]}
        self.assertEqual([f["year"] for f in layers["eco-canopy"]], [2019, 2020])
        for key in ("eco-score", "eco-support", "eco-hatch", "eco-height"):
            self.assertEqual([f["year"] for f in layers[key]], [2020])
        score = layers["eco-score"][0]
        self.assertEqual(score["coverage"], 100)
        self.assertEqual(score["treeCoverage"]["summer"], 50)
        self.assertEqual(api.asset_archive(score["asset"]), self.target.name)
        file = self.root / score["values"]["path"]
        with gdal.Open(str(file)) as ds:
            array = ds.ReadAsArray()
            x, _, _, y, _, _ = ds.GetGeoTransform()
        col, row = int((500010-x)/10), int((y-4100400)/10)
        np.testing.assert_equal(array[row:row+60, col:col+60], 55)
        np.testing.assert_equal(array[row:row+60, col+60:col+120], 70)
        lon, lat, _ = osr.CoordinateTransformation(crs(25830), crs(4326)).TransformPoint(501000, 4100100)
        with patch.object(eco_pixels, "_single", side_effect=eco_pixels._inspect):
            sample = eco_pixels.block(self.root, dict(asset=score["asset"], layer="eco-score",
                                                       lon=lon, lat=lat, compact=True))
        self.assertEqual(sample["values"], [70])
        response = Mock()
        response.server.archives = self.root
        Handler.values(response, self.target, "eco-score", score["asset"])
        response.download.assert_called_once_with(file)
        with closing(readonly(self.target)) as db:
            z, x, y, tile = db.execute("SELECT z,x,y,data FROM tiles WHERE asset=? LIMIT 1", (score["asset"],)).fetchone()
        Handler.get_tile(response, "andarax", record["revision"], score["asset"], (z, x, y))
        self.assertEqual(response.respond.call_args.args[:2], (200, tile))
        with patch.object(model, "_write_windows", side_effect=AssertionError("Unchanged inputs")):
            eco_trees.build(self.root, self.weights, Mock(), require_all=True)
        self.assertFalse(list(self.root.glob("tree-work-*")))

    def test_check_published_inputs_without_rebuilding_unchanged_years(self):
        from regional_dynamics import STATUS
        path = self.root / STATUS
        path.parent.mkdir(parents=True, exist_ok=True)
        write_record(path, dict(revision="first", state="running"))
        weights = dict(self.weights, summer=10)
        eco_trees.build(self.root, weights, Mock())
        first = read_manifest(self.target)
        write_record(path, dict(revision="first", state="waiting"))
        self.assertNotIn("scoreUpdate", api.status(self.root)["treeSources"])
        write_record(path, dict(revision="next", state="waiting"))
        self.assertIn("Regional inputs changed", api.status(self.root)["treeSources"]["scoreUpdate"])
        with patch.object(model, "read_window", side_effect=AssertionError("Unchanged inputs")):
            eco_trees.build(self.root, weights, Mock())
        self.assertNotIn("scoreUpdate", api.status(self.root)["treeSources"])
        self.assertEqual(read_manifest(self.target)["revision"], first["revision"])

    def test_partial_inputs_are_reported_and_failed_build_leaves_previous_publication(self):
        self.strip.unlink()
        eco_trees.build(self.root, self.weights, Mock(), require_all=True)
        first = read_manifest(self.target)
        frame = next(l["frames"][0] for l in first["regionalTree"]["layers"] if l["id"] == "eco-score")
        self.assertEqual(frame["coverage"], 50)
        with patch.object(model, "read_window", side_effect=ValueError("test")):
            with self.assertRaisesRegex(ValueError, "test"):
                eco_trees.build(self.root, self.weights, Mock())
        self.assertEqual(read_manifest(self.target)["revision"], first["revision"])
        eco_trees.build(self.root, self.weights, Mock())
        last = read_manifest(self.target)
        self.assertNotEqual(first["revision"], last["revision"])
        frames = next(l["frames"] for l in last["regionalTree"]["layers"] if l["id"] == "eco-score")
        self.assertEqual([f["year"] for f in frames], [2019, 2020])
        self.assertEqual(frames[1]["coverage"], 100)
        # A second publication runs automatic cleanup. Original and mainland
        # frames live in different catalogues in this same database.
        with closing(readonly(self.target)) as db:
            for layer in [*last["layers"], *last["regionalTree"]["layers"]]:
                for entry in layer["frames"]:
                    self.assertTrue((self.root / entry["values"]["path"]).is_file(), entry["asset"])
                    self.assertIsNotNone(db.execute("SELECT id FROM assets WHERE id=?", (entry["asset"],)).fetchone())
            self.assertIsNone(db.execute("SELECT id FROM assets WHERE id=?", (frame["asset"],)).fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM tiles WHERE asset=? LIMIT 1", (frames[1]["asset"],)).fetchone())
        self.assertFalse((self.root / frame["values"]["path"]).exists())
        self.assertFalse(list(self.root.glob("tree-work-*")))

    def test_repair_unchanged_year_with_missing_regional_display_asset_or_values(self):
        eco_trees.build(self.root, self.weights, Mock())
        first = read_manifest(self.target)
        layers = {l["id"]: l["frames"] for l in first["regionalTree"]["layers"]}
        asset = layers["eco-score"][0]["asset"]
        missing = self.root / layers["eco-height"][0]["values"]["path"]
        with ArchiveWriter(self.target, append=True) as writer:
            with writer.db:
                writer.db.execute("DELETE FROM tiles WHERE asset=?", (asset,))
                writer.db.execute("DELETE FROM assets WHERE id=?", (asset,))
        self.assertFalse(eco_trees._intact(self.target, first))
        missing.unlink()
        eco_trees.build(self.root, self.weights, Mock())
        self.assertTrue(eco_trees._intact(self.target, first))
        self.assertEqual(read_manifest(self.target)["revision"], first["revision"])
        with closing(readonly(self.target)) as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM tiles WHERE asset=? LIMIT 1", (asset,)).fetchone())

    def test_invalid_mainland_publication_cannot_replace_the_last_working_maps(self):
        eco_trees.build(self.root, self.weights, Mock())
        broken = read_manifest(self.target)
        broken["regionalTree"]["layers"][0]["frames"][0]["asset"] = "missing"
        with ArchiveWriter(self.target, append=True) as writer:
            with self.assertRaisesRegex(ValueError, "missing asset"):
                writer.publish(broken)
        self.assertTrue(eco_trees._intact(self.target, read_manifest(self.target)))
