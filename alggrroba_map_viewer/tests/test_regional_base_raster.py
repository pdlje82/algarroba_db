"""Generate, validate and resume regional reference rasters without network access."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, write_record
from regional_terrain import INDEX

try:
    from osgeo import gdal
    import numpy as np
    from PIL import Image
except ImportError:
    gdal = None

if gdal:
    import regional_base_raster as base
    from geodata import NODATA, lonlat_bounds, make_raster, rectangle


@unittest.skipUnless(gdal, "Run with QGIS Python.")
class RegionalBaseRasterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bounds = (530000, 4100000, 530800, 4100800)
        self.region = dict(utm=self.bounds, cutline=rectangle(self.bounds), bounds=lonlat_bounds(self.bounds))
        self.events = []
        self.fetch = self.enterContext(patch.object(base, "fetch", side_effect=AssertionError("Unexpected download")))

    def pack(self, product):
        target = self.root / ("andarax.regional-" + product + ".sqlite")
        with ArchiveWriter(target, resume=True) as db:
            layers = base.pack(db, self.region, product, lambda *args: self.events.append(args))
            frames = {item["id"]: item["frames"][0] for item in layers}
            for f in frames.values():
                self.assertTrue(f["asset"].startswith("base-" + product + "-"))
                row = db.db.execute("SELECT COUNT(*) FROM tiles WHERE asset=?", (f["asset"],)).fetchone()
                self.assertGreater(row[0], 0)
                self.assertTrue((self.root / f["values"]["path"]).is_file())
            return frames

    def values(self, spec):
        with gdal.Open(str(self.root / spec["values"]["path"])) as data:
            return data.ReadAsArray()

    def heights(self):
        key = "a"*20
        directory = self.root / INDEX.parent / key
        (directory / "heights").mkdir(parents=True)
        write_record(self.root / INDEX, {"key": key})
        write_record(directory / "dem.json", {"regional": True})
        for i in range(2):
            x = 529980 + i*420
            bounds = (x, 4099980, x+420, 4100820)
            row = 100 + np.maximum(20, np.arange(84, dtype=np.float32) + i*84)
            path = directory / "heights" / ("5-" + "-".join(map(str, bounds)) + ".tif")
            with gdal.Translate(str(path), make_raster(bounds, np.tile(row, (168, 1))), format="GTiff"):
                pass
        return path

    def test_padded_terrain_preserves_seams_and_masks_only_after_derivation(self):
        self.heights()
        hole = rectangle((530180, 4100180, 530220, 4100220))
        self.region["cutline"] = self.region["cutline"].Difference(hole)
        frames = self.pack("terrain")
        self.fetch.assert_not_called()
        self.assertEqual(list(frames), ["elevation", "hillshade", "slope", "aspect"])
        self.assertEqual(frames["elevation"]["values"]["transform"], [530000, 20, 0, 4100800, 0, -20])
        self.assertEqual(frames["slope"]["validCells"], 1596)
        self.assertLess(frames["aspect"]["validCells"], 1596)
        self.assertEqual(self.values(frames["aspect"])[0, 0], NODATA)
        self.assertEqual(self.values(frames["elevation"])[0, 19], 181.5)
        for key in frames:
            self.assertEqual(self.values(frames[key])[30, 9], NODATA)
        for key, expected in (("slope", np.degrees(np.arctan(.2))), ("aspect", 270)):
            values = self.values(frames[key])
            np.testing.assert_allclose(values[:, 12:], expected, atol=.001)
            self.assertAlmostEqual(values[30, 8], expected, places=4)
        self.assertEqual(frames, self.pack("terrain"))

    def test_missing_terrain_never_uses_rendered_shading_or_silent_network_fallback(self):
        with self.assertRaisesRegex(ValueError, "Prepare regional terrain"):
            self.pack("terrain")
        self.heights().unlink()
        with self.assertRaisesRegex(ValueError, "Repair regional terrain"):
            self.pack("terrain")
        self.fetch.assert_not_called()

    def _photo(self, name, product, first, last, value, *, gap=False):
        from geodata import keep_values
        key = base.AERIAL[product][0]
        pixels = np.full((4, 80, last-first), value, dtype=np.uint8)
        pixels[3] = 255
        if gap:
            pixels[3, 5, 0] = 0
        bounds = (530000+10*first, 4100000, 530000+10*last, 4100800)
        grid = make_raster(bounds, pixels, nodata=None)
        with ArchiveWriter(self.root / name) as writer:
            row = dict(asset=key, values=keep_values(writer.target, key, grid))
            with writer.write_asset(key, row, allow_empty=True):
                pass
            writer.publish(dict(title="Saved imagery", bounds=[], boundary={}, base=key, start="", end="",
                                revision="old", coverage=[], layers=[dict(id=key, frames=[row])]))

    @staticmethod
    def _png(width, height, value=118, gap=False):
        output = BytesIO()
        image = Image.new("RGBA", (width, height), (value, value, value, 255))
        if gap:
            image.putpixel((0, 0), (0, 0, 0, 0))
        image.save(output, "PNG")
        return output.getvalue()

    def test_historical_reuses_both_aligned_surveys_and_records_source_gaps(self):
        self._photo("andarax.sqlite", "historic", 0, 33, 72)
        self._photo("al20.sqlite", "historic", 30, 50, 84)
        self.fetch.side_effect = lambda url, params: self._png(params["WIDTH"], params["HEIGHT"], gap=True)
        spec = self.pack("historic")["al20-ams-series-b"]
        self.assertEqual(self.fetch.call_count, 1)
        url, request = self.fetch.call_args.args
        self.assertEqual(url, base.PNOA_HISTORIC)
        self.assertEqual(request["LAYERS"], "AMS_1956-1957")
        self.assertEqual(request["BBOX"], "530500,4100000,530800,4100800")
        self.assertEqual((request["WIDTH"], request["HEIGHT"]), (30, 80))
        pixels = self.values(spec)
        self.assertEqual(spec["captured"], "1956-01-01")
        self.assertIn("American Series B", spec["label"])
        self.assertEqual(spec["reusedCells"], 4000)
        self.assertEqual(spec["fetchedCells"], 2399)
        self.assertEqual(spec["sourceGapCells"], 1)
        self.assertEqual(spec["validCells"], 6399)
        self.assertEqual(pixels[3, 0, 50], 0)
        np.testing.assert_equal(pixels[0, 1, [0, 32, 33, 49, 50, 79]], [72, 72, 84, 84, 118, 118])
        self.assertEqual(self.pack("historic")["al20-ams-series-b"], spec)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertFalse(list((self.root / "regional" / "imagery").rglob("*.png")))

    def test_current_reuses_existing_regional_maps_and_respects_holes(self):
        self._photo("andarax.regional-aerial.sqlite", "aerial", 0, 80, 56, gap=True)
        self._photo("andarax.sqlite", "aerial", 0, 20, 33)
        hole = rectangle((530180, 4100180, 530220, 4100220))
        self.region["cutline"] = self.region["cutline"].Difference(hole)
        spec = self.pack("aerial")["al20-pnoa-current"]
        self.assertEqual(spec["reusedCells"], 6384)
        self.assertEqual(spec["fetchedCells"], 0)
        self.assertEqual(spec["captured"], "")
        self.assertEqual(spec["coverage"], 100)
        pixels = self.values(spec)
        self.assertEqual(pixels[0, 0, 0], 56)
        self.assertEqual(pixels[0, 5, 0], 33)
        self.assertEqual(pixels[3, 60, 19], 0)
        self.fetch.assert_not_called()

    def test_survey_resume_only_retries_the_unreadable_crop(self):
        self._photo("andarax.sqlite", "historic", 0, 80, 56)
        real_blocks = base.blocks
        self.enterContext(patch.object(base, "blocks", lambda rect, res, size: real_blocks(rect, res, 40)))
        self.fetch.side_effect = [self._png(40, 40, 20), self._png(39, 40)]
        with self.assertRaisesRegex(ValueError, "unreadable"):
            self.pack("aerial")
        self.assertEqual(len(list((self.root / "regional" / "imagery").rglob("*.png"))), 1)
        self.fetch.side_effect = [self._png(40, 40, n) for n in (30, 40, 50)]
        spec = self.pack("aerial")["al20-pnoa-current"]
        self.assertEqual(self.fetch.call_count, 5)
        self.assertEqual(self.fetch.call_args.args[0], base.PNOA_CURRENT)
        self.assertEqual(self.fetch.call_args.args[1]["LAYERS"], "OI.OrthoimageCoverage")
        self.assertEqual(spec["validCells"], 6400)
        pixels = self.values(spec)
        np.testing.assert_equal(pixels[0, ::40, ::40], [[20, 30], [40, 50]])

    def test_sparse_rectangles_avoid_gaps_between_separate_municipalities(self):
        missing = np.zeros((1600, 1600), dtype=bool)
        missing[:20, :10] = True
        missing[-20:, -10:] = True
        self.assertEqual(list(base._windows(missing)), [(0, 0, 10, 20), (1590, 1580, 10, 20)])

    def test_entirely_transparent_provider_response_never_blocks_retry(self):
        blank = BytesIO()
        Image.new("RGBA", (80, 80)).save(blank, "PNG")
        self.fetch.side_effect = [blank.getvalue(), self._png(80, 80)]
        with self.assertRaisesRegex(ValueError, "no visible cells"):
            self.pack("historic")
        spec = self.pack("historic")["al20-ams-series-b"]
        self.assertEqual(self.fetch.call_count, 2)
        self.assertEqual(spec["coverage"], 100)
