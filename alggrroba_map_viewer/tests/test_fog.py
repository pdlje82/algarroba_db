"""Offline fog integration with synthetic weather, municipal masks and tiny local archives."""

from io import BytesIO
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, STUDY_AREA, write_record
import fog
from regional_runtime import APPROVED

try:
    import numpy as np
    from PIL import Image
except ImportError:
    np = None

try:
    from osgeo import gdal, osr
except ImportError:
    gdal = None

A, B = APPROVED[:2]
ASSET = "fog-123456abcdef-radiation-frequency-20210101-20251231-801-24-900-1800"


class FogAssetTests(unittest.TestCase):
    def test_import_status_guards_duplicate_jobs_and_reports_failures(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Hold the queued job until we have inspected the in-progress state.
        with patch("eco_api.worker", side_effect=ValueError("weather unavailable")) as worker, \
                patch("fog.threading.Thread") as thread:
            self.assertTrue(fog.start(root)["busy"])
            try:
                with self.assertRaisesRegex(ValueError, "already running"):
                    fog.start(root)
            finally:
                thread.call_args.kwargs["target"]()
            worker.assert_called_once_with(root, "fog-prepare", {})
        state = fog.status(root)
        self.assertFalse(state["busy"])
        self.assertFalse(state["ready"])
        self.assertIn("weather unavailable", state["error"])

    def test_only_supported_requests(self):
        rev, decoded = fog.parse(ASSET)
        self.assertEqual(rev, "123456abcdef")
        self.assertEqual(decoded, dict(type="radiation", quantity="frequency", months=[1, 12],
                                       first="2021-01-01", last="2025-12-31", hour=24,
                                       base=900, top=1800))
        for before, after in (("frequency", "../file"), ("frequency", "count"), ("radiation", "hail"),
                              ("123456abcdef", "xxx"), ("801", "0"), ("-24-", "-25-"),
                              ("20210101", "20200229"), ("20210101", "20210229"),
                              ("20251231", "20260101"), ("900-1800", "1800-1800"),
                              ("900-1800", "0-5001"), ("20210101-20251231", "20210120-20210101")):
            with self.subTest(after=after), self.assertRaises(ValueError):
                fog.parse(ASSET.replace(before, after))


@unittest.skipIf(np is None, "Install NumPy and Pillow to render fog.")
class FogMapTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = self.root / fog.FOLDER
        folder.mkdir(parents=True)
        self.assertFalse(fog.status(self.root)["ready"])
        # Two adjacent pixels share the same regional weather. Only the first
        # sits in a valley deep enough to pass the radiation screening rule.
        self.x, self.y = 32312, 25509
        self.lon = (self.x + .5) * 360 / fog.WORLD - 180
        self.lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (self.y + .5) / fog.WORLD))))
        self.next_lon = self.lon + 360 / fog.WORLD
        np.savez(folder / "terrain.npz", x=[self.x, self.x + 1], y=[self.y, self.y],
                 lon=[self.lon, self.next_lon], lat=[self.lat] * 2, town=[A, B],
                 height=[450., 1200.], cold=[1., 0.], exposure=[0., 1.],
                 slope=[1., 20.], aspect=[180., 0.])
        weather = {key: np.full((1, 24), value, dtype="f") for key, value in
                   dict(t=10, d=8, u=0, v=0, cloud=0, low=0, solar=0).items()}
        weather["solar"][0, 12:] = 300
        np.savez(folder / "weather.npz", lon=[-2.5], lat=[37.], **weather)
        self.rev = fog.status(self.root)["revision"]
        self.asset = ASSET.replace("123456abcdef", self.rev)
        self.point = dict(asset=self.asset, lon=self.lon, lat=self.lat)
        self.body = dict(lon=self.lon, lat=self.lat, first="2021-01-01",
                         last="2021-01-01", type="radiation", source="legacy")

    def test_default_history_cannot_silently_read_reference(self):
        state = fog.status(self.root)
        self.assertTrue(state["ready"])
        self.assertFalse(state["overview"]["history"]["ready"])
        query = self.body.copy()
        del query["source"]
        with self.assertRaisesRegex(ValueError, "CERRA"):
            fog.profile(self.root, query)
        with patch("eco_api.worker", return_value={"years": []}) as worker, patch("fog._load", side_effect=AssertionError):
            self.assertEqual(fog.profile(self.root, query, ecology=True), {"years": []})
            self.assertEqual(worker.call_args.args[1], "fog-ecology")

    def test_pixels_match_map_tiles_and_profiles(self):
        state = fog.status(self.root)
        self.assertTrue(state["ready"])
        self.assertFalse(state["busy"])
        self.assertEqual(state["scales"]["frequency"]["unit"], "%")
        raw = fog.tile(self.root, self.asset, 8, self.x // 256, self.y // 256)
        with Image.open(BytesIO(raw)) as tile:
            for index, (lon, percent) in enumerate(((self.lon, 50), (self.next_lon, 0))):
                pixel = fog.pixel(self.root, {**self.point, "lon": lon})
                self.assertEqual(pixel["values"], [percent])
                self.assertEqual(pixel["unit"], "%")
                color = state["scales"]["frequency"]["legend"][-1 if percent else 0]["color"]
                self.assertEqual(tile.getpixel((self.x % 256 + index, self.y % 256)),
                                 (*bytes.fromhex(color[1:]), 255))
            self.assertEqual(tile.getpixel((self.x % 256, self.y % 256 + 1))[3], 0)
        self.assertIsNone(fog.tile(self.root, self.asset, 8, 0, 0))
        self.assertFalse(fog.pixel(self.root, {**self.point, "lat": 38.})["available"])
        result = fog.profile(self.root, self.body)
        self.assertEqual((result["hours"], result["validHours"], result["height"]), (12, 24, 450))
        self.assertEqual(result["dominant"], "radiation")
        json.dumps(result, allow_nan=False)
        with self.assertRaisesRegex(ValueError, "active"):
            fog.profile(self.root, {**self.body, "lon": -4.})

    def test_selection_invalidates_cached_maps(self):
        self.assertTrue(fog.pixel(self.root, self.point)["available"])
        write_record(self.root / STUDY_AREA, {"selection": [B]})
        rev = fog.status(self.root)["revision"]
        self.assertNotEqual(rev, self.rev)
        with self.assertRaisesRegex(ValueError, "changed"):
            fog.pixel(self.root, self.point)
        selected = self.asset.replace(self.rev, rev)
        self.assertFalse(fog.pixel(self.root, {**self.point, "asset": selected})["available"])
        with self.assertRaisesRegex(ValueError, "active"):
            fog.profile(self.root, self.body, ecology=True)
        with Image.open(BytesIO(fog.tile(self.root, selected, 8, self.x // 256, self.y // 256))) as tile:
            self.assertEqual(tile.getpixel((self.x % 256, self.y % 256))[3], 0)
            self.assertEqual(tile.getpixel((self.x % 256 + 1, self.y % 256))[3], 255)

    def test_mechanism_labels_and_simulated_cloud_height(self):
        dominant = self.asset.replace("frequency", "dominant")
        simulated = self.asset.replace("frequency", "immersion")
        for lon, expected, covered in ((self.lon, "Radiation", 0), (self.next_lon, "None", 100)):
            result = fog.pixel(self.root, dict(asset=dominant, lon=lon, lat=self.lat))
            self.assertEqual(result["labels"][result["values"][0]], expected)
            pixel = fog.pixel(self.root, dict(asset=simulated, lon=lon, lat=self.lat))
            self.assertEqual(pixel["values"], [covered])

    def test_never_converts_missing_hours_to_zero(self):
        absent = self.asset.replace("-801-", "-002-")
        self.assertFalse(fog.pixel(self.root, {**self.point, "asset": absent})["available"])
        raw = fog.tile(self.root, absent, 8, self.x // 256, self.y // 256)
        with Image.open(BytesIO(raw)) as image:
            self.assertIsNone(image.getbbox())


@unittest.skipIf(gdal is None or np is None, "Run with QGIS Python.")
class FogPreparationTests(unittest.TestCase):
    def setUp(self):
        # Match the viewer's canonical archive root even with a Windows 8.3 TEMP path.
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / "regional").mkdir()
        self.region = {"type": "Polygon", "coordinates": [[[-3, 36], [-2, 36], [-2, 38], [-3, 38], [-3, 36]]]}
        write_record(self.root / "regional/municipalities.geojson", {
            "features": [{"properties": {"id": A, "proposed": True}, "geometry": self.region}]})

    def test_sheltered_valley_and_missing_terrain(self):
        import fog_prepare
        h = np.full((9, 9), 800., dtype="f")
        h[4, 4], h[8, 8] = 100, np.nan
        cold, exposed = fog_prepare._context(h)
        self.assertEqual(len(cold), 80)
        self.assertEqual(cold[40], 1)
        self.assertEqual(exposed[40], 0)
        self.assertEqual(cold[0], 0)
        self.assertEqual(exposed[0], 1)
        with self.assertRaisesRegex(ValueError, "terrain"):
            fog_prepare.terrain(self.root, lambda *args: None)

    def test_prepare_terrain_from_local_grid(self):
        import fog_prepare
        folder = self.root / "regional/terrain" / ("a" * 20)
        folder.mkdir(parents=True)
        write_record(folder.parent / "current.json", dict(key=folder.name))
        write_record(folder / "dem.json", {})
        write_record(folder / "terrain.json", dict(bounds=[540000, 4090000, 543000, 4093000],
                     width=100, height=100, epsg=25830, missing=65535, revision="test"))
        cells = np.full((100, 100, 3), [750, 150, 900], dtype="<u2")
        cells.tofile(folder / "terrain.bin")
        (self.root / fog.FOLDER).mkdir()
        with patch("fog_weather.prepare") as download:
            status = fog_prepare.prepare(self.root)
            download.assert_called_once()
        self.assertEqual(status["towns"], 1)
        self.assertGreater(status["cells"], 4)
        with np.load(self.root / fog.FOLDER / "terrain.npz") as result:
            np.testing.assert_allclose(result["height"], 750.)
            np.testing.assert_allclose(result["slope"], 15., atol=.05)
            np.testing.assert_allclose(result["aspect"], 90., atol=.05)
            self.assertEqual(set(result["town"]), {A})
            self.assertEqual(fog._index(result, result["lon"][0], result["lat"][0]), 0)

    def _archive(self, name, layer, observations):
        # The real native probe reader should accept dates in either archive.
        with ArchiveWriter(self.root / name) as writer:
            frames = []
            for date, value in observations.items():
                asset = f"sample-{date}"
                path = Path("values") / layer / f"{asset}.tif"
                (self.root / path.parent).mkdir(parents=True, exist_ok=True)
                ref = osr.SpatialReference()
                ref.ImportFromEPSG(4326)
                with gdal.GetDriverByName("GTiff").Create(str(self.root / path), 1, 1, 5, gdal.GDT_Float32) as ds:
                    ds.SetSpatialRef(ref)
                    ds.SetGeoTransform((-3., 1., 0., 38., 0., -2.))
                    ds.GetRasterBand(1).Fill(value)
                    ds.GetRasterBand(2).Fill(1)
                with writer.write_asset(asset, {}, allow_empty=True):
                    pass
                frames.append(dict(asset=asset, captured=date, values=dict(path=path.as_posix())))
            writer.publish(dict(title="Synthetic", bounds=[], boundary=self.region, revision="test", base=layer,
                                start="", end="", coverage=[], layers=[dict(id=layer, frames=frames)]))

    def test_ecology_matches_only_complete_summers(self):
        from eco_pixels import MONTHLY
        from fog_prepare import ecology
        from ndvi_series import archive_name
        self._archive(archive_name("monthly"), MONTHLY, {
            "2022-06-30": .3, "2022-07-31": .6, "2022-08-31": .9, "2023-06-30": .5})
        self._archive("andarax.sqlite", "ndmi", {
            "2022-06-10": .1, "2022-06-11": .3, "2022-07-18": .4, "2022-08-02": .6})
        body = dict(lon=-2.5, lat=37, first="2021-06-02", last="2024-08-30")
        with patch("regional_rain.sample", side_effect=[2, 0, 3, 0, None, 1]):
            results = ecology(self.root, body)["years"]
        # Months have equal weight even though June has two moisture captures.
        self.assertEqual([r["year"] for r in results], [2022, 2023])
        self.assertEqual(results[0]["rain"], 5)
        self.assertAlmostEqual(results[0]["ndvi"], .6)
        self.assertAlmostEqual(results[0]["ndmi"], .4)
        self.assertEqual(results[1], dict(year=2023, rain=None, ndvi=None, ndmi=None))
