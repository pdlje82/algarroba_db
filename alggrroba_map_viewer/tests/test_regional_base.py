"""Exercise the municipal layers using tiny local archives and no network calls."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from archive import ArchiveWriter, STUDY_AREA, preparation_lock, read_record, write_record
import eco_pixels
import regional_base as base
import regional_runtime as runtime

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    import numpy as np
    from geodata import keep_values, make_raster, NODATA
except ImportError:
    np = None


WEST, EAST = runtime.APPROVED[:2]
NEIGHBOUR = next(code for code in runtime.ITEMS if code not in runtime.APPROVED)
ASSET = "base-terrain-elevation-1234"
BOUNDS = (-2.75, 36.9, -2.25, 37.3)
TILE = (8, 126, 99)


def municipality(code, west, east):
    ring = [[west, 36.9], [east, 36.9], [east, 37.3], [west, 37.3], [west, 36.9]]
    shape = dict(type="Polygon", coordinates=[ring])
    if code == EAST:
        shape = dict(type="MultiPolygon", coordinates=[[ring]])
    return dict(type="Feature", properties=dict(id=code), geometry=shape)


class RegionalBaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / base.FOLDER).mkdir(parents=True)
        self.path = self.root / base.file_for("terrain")
        write_record(self.root / "regional/municipalities.geojson", dict(type="FeatureCollection", features=[
            municipality(WEST, -2.75, -2.5), municipality(EAST, -2.5, -2.25),
            municipality(NEIGHBOUR, -2.25, -2.0)]))

    def select(self, *codes):
        write_record(self.root / STUDY_AREA, {"selection": list(codes)})

    def publish(self, codes=None, payload=b"tile", values=None):
        with ArchiveWriter(self.path) as writer:
            layers = []
            for name in base.PRODUCTS["terrain"][2]:
                row = {"asset": ASSET.replace("elevation", name), "captured": ""}
                if values is not None:
                    row["values"] = values
                with writer.write_asset(row["asset"], row) as save:
                    save([(*TILE, "image/png", payload)])
                layers.append(dict(id=name, title="Regional", frames=[row]))
            writer.publish(dict(title="Elevation", bounds=BOUNDS, boundary={}, base="elevation",
                                municipalities=codes if codes is not None else runtime.APPROVED,
                                start="", end="", coverage=[], revision="r1", layers=layers))

    def attach(self):
        original = dict(id="elevation", title="Original")
        manifest = dict(revision="initial", regional={}, layers=[original, {"id":"other"}])
        base.attach(self.root, manifest)
        self.assertIn("terrain", manifest["regional"]["baseProducts"])
        ids = [layer["id"] for layer in manifest["layers"]]
        self.assertEqual(ids[:2], ["elevation", "other"])
        self.assertEqual(len(ids), len(set(ids)))
        return manifest

    def test_only_a_complete_approved_catalogue_supersedes_the_local_survey(self):
        self.assertEqual(self.attach()["revision"], "initial")
        self.path.write_bytes(b"interrupted publication")
        self.assertEqual(self.attach()["layers"][0]["title"], "Original")
        self.publish(codes=runtime.APPROVED[:-1] + [NEIGHBOUR])
        self.assertNotIn("terrain", base.status(self.root)["published"])
        self.assertEqual(self.attach()["layers"][0]["title"], "Original")
        self.publish(codes=list(reversed(runtime.APPROVED)))
        result = self.attach()
        self.assertNotEqual(result["revision"], "initial")
        layer = result["layers"][0]
        self.assertEqual(layer["regionalBase"], "terrain")
        self.assertEqual(layer["regionalRevision"], "r1")
        self.assertEqual(base.status(self.root)["published"]["terrain"]["revision"], "r1")
        layer["frames"][0]["asset"] = "mutated-ui-frame"
        self.assertEqual(self.attach()["layers"][0]["frames"][0]["asset"], ASSET)

    @unittest.skipUnless(Image, "Pillow is required for regional tile masks.")
    def test_mask_switches_with_selection_and_keeps_source_transparency(self):
        image = Image.new("RGBA", (256, 256), (40, 100, 140, 212))
        image.putpixel((28, 140), (0, 0, 0, 0))
        encoded = BytesIO()
        image.save(encoded, "PNG")
        self.publish(payload=encoded.getvalue())
        self.assertEqual(base.tile(self.root, ASSET, *TILE), ("image/png", encoded.getvalue()))
        for selected, left, right in ((WEST, 212, 0), (EAST, 0, 212)):
            self.select(selected, NEIGHBOUR)
            mime, data = base.tile(self.root, ASSET, *TILE)
            self.assertEqual(mime, "image/png")
            with Image.open(BytesIO(data)) as masked:
                alpha = masked.getchannel("A")
                self.assertEqual(alpha.getpixel((40, 140)), left)
                self.assertEqual(alpha.getpixel((80, 140)), right)
                self.assertEqual(alpha.getpixel((28, 140)), 0)
                self.assertEqual(alpha.getpixel((120, 140)), 0)
        self.select(NEIGHBOUR)
        self.assertIsNone(base.tile(self.root, ASSET, *TILE))
        self.select()
        self.assertIsNone(base.tile(self.root, ASSET, *TILE))

    def test_probe_keeps_the_selection_of_the_displayed_map(self):
        self.publish()
        self.select(WEST)
        frame = self.attach()["layers"][0]["frames"][0]
        self.select(EAST)
        body = dict(lon=-2.6, lat=37, regionalRevision=frame["regionalRevision"])
        self.assertEqual(base.location(self.root, body), (WEST,))
        del body["regionalRevision"]
        self.assertIsNone(base.location(self.root, body))

    def test_queue_reuses_releases_and_reports_failures_without_blocking_next_product(self):
        self.publish()
        keys = [k for k in base.PRODUCTS if k != "terrain"]
        with patch.object(base, "_space"), patch.object(base.threading, "Thread") as thread, \
                patch("eco_api.worker", side_effect=[ValueError("test outage"), *[dict(product=k) for k in keys[1:]]]):
            self.assertTrue(base.start(self.root, dict(product="missing"))["busy"])
            thread.call_args.kwargs["target"]()
        status = base.status(self.root)
        self.assertFalse(status["busy"])
        self.assertEqual(status["queue"], dict(jobs=keys, done=keys[1:], errors={keys[0]:"test outage"}))

    def test_unknown_products_and_stale_paths_are_rejected(self):
        self.assertEqual(base.source_for(self.root, ASSET), self.path)
        for key in ("base-fake-1234", "../terrain", "base-../../other", None):
            with self.assertRaises(ValueError):
                base.source_for(self.root, key)
        self.select(WEST)
        (self.root / "outside.tif").write_bytes(b"invalid reference")
        self.publish(values={"path": "values/../outside.tif"})
        probe = dict(asset=ASSET, layer="elevation", lon=-2.625, lat=37.)
        with self.assertRaisesRegex(ValueError, "numerical map"):
            eco_pixels._point(self.root, probe)
        with self.assertRaisesRegex(ValueError, "another layer"):
            eco_pixels._point(self.root, dict(probe, layer="slope"))
        self.assertFalse(eco_pixels._point(self.root, dict(probe, asset=ASSET+"-old"))["available"])
        self.assertFalse(eco_pixels._point(self.root, dict(probe, lon=-2.375))["available"])

    def test_lock_rejects_duplicate_imports_and_a_stale_job_becomes_resumable(self):
        write_record(self.root / base.FOLDER / "status.json", dict(state="running", product="terrain"))
        with preparation_lock(self.root / base.LOCK):
            self.assertTrue(base.status(self.root)["busy"])
            with self.assertRaisesRegex(ValueError, "already"):
                base.start(self.root, {"product":"terrain"})
        status = base.status(self.root)
        self.assertEqual(status["state"], "paused")
        self.assertFalse(status["busy"])
        with patch("regional_jobs.space", return_value={"blocked":"Reserve 50 GB"}):
            with self.assertRaisesRegex(ValueError, "Reserve 50 GB"):
                base.start(self.root, {"product":"terrain"})
        self.assertFalse(base.status(self.root)["busy"])

    def test_worker_failure_is_visible_and_can_be_retried(self):
        with patch.object(base, "_space"), patch.object(base.threading, "Thread") as thread, \
                patch("eco_api.worker", side_effect=[ValueError("test outage"), {"product":"terrain"}]):
            for state in ("failed", "complete"):
                self.assertTrue(base.start(self.root, dict(product="terrain"))["busy"])
                thread.call_args.kwargs["target"]()
                status = base.status(self.root)
                self.assertEqual(status["state"], state)
                self.assertFalse(status["busy"])
                if state == "failed":
                    self.assertIn("test outage", status["message"])

    @unittest.skipUnless(np is not None and Image, "Run with QGIS Python to prepare the miniature survey.")
    def test_published_survey_matches_the_validated_municipal_report(self):
        from geodata import ANALYSIS_CRS, geometry_bounds, normalized_bounds, rectangle, transform_geometry
        bounds = (-2.506, 37.19, -2.494, 37.2)
        cutline = transform_geometry(rectangle(bounds), 4326, ANALYSIS_CRS)
        region = dict(ids=[WEST, EAST], utm=normalized_bounds(geometry_bounds(cutline), 20),
                      bounds=bounds, boundary={}, cutline=cutline)

        def image(_, query):
            output = BytesIO()
            Image.new("RGBA", (query["WIDTH"], query["HEIGHT"]), (67, 67, 67, 255)).save(output, "PNG")
            return output.getvalue()

        with patch.object(runtime, "APPROVED", region["ids"]), patch.object(base, "region_for", return_value=region), \
                patch.object(base.shutil, "disk_usage", return_value=SimpleNamespace(free=200_000_000_000)), \
                patch("regional_base_raster.fetch", side_effect=image):
            result = base.execute(self.root, "historic")
            manifest = dict(layers=[], revision="legacy", regional={})
            base.attach(self.root, manifest)
        report = read_record(self.root / base.FOLDER / "historic-coverage.json")
        self.assertEqual(result["revision"], report["revision"])
        layer, = manifest["layers"]
        row, = layer["frames"]
        self.assertEqual(row["captured"], "1956-01-01")
        self.assertEqual(row["municipalCoverage"], report["layers"][layer["id"]][row["asset"]])
        for town in (WEST, EAST):
            self.assertGreater(row["municipalCoverage"][town]["valid"], 1000)
        self.assertEqual(row["validCells"], sum(r["valid"] for r in row["municipalCoverage"].values()))

    @unittest.skipUnless(np is not None, "Run with QGIS Python to sample native GeoTIFFs.")
    def test_coverage_counts_numeric_nodata_and_alpha_and_probe_reads_only_selected_cell(self):
        values = np.array([[800, 900, 500, NODATA], [600, 700, 400, 300]], dtype=np.float32)
        raster = make_raster(BOUNDS, values, epsg=4326, names=["Elevation"], units=["m"])
        pixels = np.full((4, 2, 4), 255, dtype=np.uint8)
        pixels[3, :, 0] = 0
        photo = make_raster(BOUNDS, pixels, epsg=4326, nodata=None)
        with ArchiveWriter(self.path) as writer:
            layer = dict(id="elevation", title="Regional", frames=[])
            for name, grid in ((ASSET, raster), (ASSET+"-photo", photo)):
                frame = dict(asset=name, values=keep_values(self.path, name, grid), captured="")
                with writer.write_asset(name, frame) as save:
                    save([(*TILE, "image/png", b"sample tile")])
                layer["frames"].append(frame)
            checks = base.validate(writer, [layer], {"ids":[WEST, EAST]}, lambda *_: None)["elevation"]
            self.assertEqual(checks[ASSET][WEST], dict(cells=4,valid=4))
            self.assertEqual(checks[ASSET][EAST], dict(cells=4,valid=3))
            self.assertEqual(checks[ASSET+"-photo"][WEST], dict(cells=4,valid=2))
            self.assertEqual(checks[ASSET+"-photo"][EAST], dict(cells=4,valid=4))
            self.assertEqual(layer["frames"][0]["municipalCoverage"], checks[ASSET])
            writer.publish(dict(title="Sample", bounds=BOUNDS, boundary={}, base="elevation", start="", end="",
                                coverage=[], revision="r2", municipalities=runtime.APPROVED, layers=[layer]))
        self.select(WEST, NEIGHBOUR)
        query = dict(lon=-2.68, lat=37.23, asset=ASSET, layer="elevation")
        value = eco_pixels._point(self.root, query, eco_pixels._inspect)
        self.assertEqual(value["values"], [800])
        self.assertEqual((value["width"], value["height"]), (1,1))
        self.select(EAST)
        self.assertFalse(eco_pixels._point(self.root, query, eco_pixels._inspect)["available"])
        value = eco_pixels._point(self.root, dict(query,lon=-2.43), eco_pixels._inspect)
        self.assertEqual(value["values"], [500])
