"""Offline checks for regional tree cover, pilot height and aerial review."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from PIL import Image
    from osgeo import gdal
    import eco_structure as structure
    import eco_structure_crops as crops
    import eco_structure_survey as survey
    from geodata import NODATA
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with GDAL, Pillow and NumPy required.") from error


def quiet(**fields):
    pass


class StructureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_require_complete_copernicus_year_and_exclude_other_tiles(self):
        for year, tile in [(2018, "E31N16"), (2018, "E32N16"), (2018, "E33N16"),
                           (2020, "E31N16"), (2020, "E33N16")]:
            (self.root / f"CLMS_HRLVLCC_TCD_S{year}_R10m_{tile}_03035_V01_R01.tif").touch()
        by_year = structure._tcd_files(self.root)
        self.assertEqual(list(by_year), [2018])
        self.assertEqual(len(by_year[2018]), 2)

    def test_copernicus_extends_saved_canopy_without_replacing_the_baseline(self):
        bounds = (493590, 4085450, 493610, 4085470)
        grid = dict(bounds=bounds, width=2, height=2, mask=np.ones((2, 2), bool))
        for year in (2017, 2021):
            path = self.root / crops.FOLDER / "su" / f"{year}-53447-81009-2-2/cover.tif"
            crops.save_tif(path, bounds, np.full((2, 2), 25, np.float32), "Canopy", "%")
        for year in (2019, 2021, 2022):
            folder = self.root / crops.FOLDER / "copernicus"
            folder.mkdir(parents=True, exist_ok=True)
            for tile in ("E31N16", "E32N16"):
                (folder / f"CLMS_HRLVLCC_TCD_S{year}_R10m_{tile}_03035_V01_R01.tif").touch()
        with patch.object(structure, "_tcd", return_value=np.full((2, 2), 72, np.float32)) as read, \
                patch.object(structure, "_frame", side_effect=lambda *args: {"year": args[5]}), \
                patch.object(crops, "_range", side_effect=AssertionError("Must stay offline")):
            layer = structure._canopy(self.root, {}, grid, MagicMock(), quiet, True)
        self.assertEqual(read.call_count, 1)
        self.assertEqual([f["year"] for f in layer["frames"]], [2017, 2021, 2022])
        self.assertEqual([f["sourceUrl"] for f in layer["frames"]], [structure.SU, structure.SU, structure.CLMS])
        self.assertIn("Copernicus", layer["source"])
        self.assertIn("Su et al.", layer["source"])

    def test_cdse_refuses_untrusted_asset_host_before_credentials_are_sent(self):
        item = {"id": "CLMS_HRLVLCC_TCD_S2018_R10m_E31N16_03035_V01_R01",
                "assets": {"data": {"alternate": {"https": {"href": "https://example.org/"}}}}}
        with patch.dict("os.environ", CDSE_ACCESS_TOKEN="test"), \
                patch.object(structure, "fetch", return_value=structure.json.dumps({"features": [item]})), \
                patch("urllib.request.build_opener") as opener:
            with self.assertRaisesRegex(ValueError, "host"):
                structure._download_tcd(self.root, {"bounds": (0, 0, 1, 1)}, quiet)
            opener.assert_not_called()

    def test_range_reader_refuses_full_and_shifted_responses(self):
        response = MagicMock()
        response.__enter__.return_value = response
        link = "https://example.org/region.tif"
        with patch.object(crops, "urlopen", return_value=response):
            for status, header in [(200, ""), (206, "bytes 2-5/100")]:
                response.status = status
                response.headers = {"Content-Range": header}
                with self.assertRaisesRegex(ValueError, "partial"):
                    crops._range(link, 1, 5)
            response.read.assert_not_called()
            response.status = 206
            response.headers = {"Content-Range": "bytes 1-4/100"}
            response.read.return_value = b"good"
            self.assertEqual(crops._range(link, 1, 5), b"good")

    def test_tree_batches_switch_inside_overlap_clip_predictions_and_reuse(self):
        grid = dict(bounds=(493590, 4085450, 493610, 4085470), width=2, height=2)

        def fake_block(job):
            path, url, _, col, width, row, end = job
            self.assertEqual((col, width, end-row), (53447, 2, 1))
            self.assertIn(f"batch_{1 if row == 81009 else 2}.tif", url)
            values = [[-.01, .1]] if row == 81009 else [[.4, 1.03]]
            crops._store_block(path, np.array(values, np.float32))
            return path

        with patch.object(crops, "_tree_index", return_value=None), \
                patch.object(crops, "_tree_block", side_effect=fake_block) as call:
            path = crops.su_coverage(self.root, grid, 2019, quiet)
            self.assertEqual(crops.su_coverage(self.root, grid, 2019, quiet), path)
            self.assertEqual(call.call_count, 2)
        with gdal.Open(str(path)) as dataset:
            np.testing.assert_allclose(dataset.ReadAsArray(), [[0, 10], [40, 100]])
        self.assertFalse(list(path.parent.glob("*.npy")))

    def test_ign_aggregation_preserves_mask_and_unknown_ground(self):
        mask = np.array([[True, True, False], [True, False, False]])
        grid = {"bounds": (500000, 4089980, 500030, 4090000)}
        tile = np.full((1200, 1200), NODATA, np.float32)
        tile[0, 0] = 3
        tile[3, 3] = 9
        tile[0, 8] = 22
        tile[4, 0] = 4
        file = self.root / crops.FOLDER / "mdsnv/500000-4090000-300.tif"
        crops.save_tif(file, (500000, 4087000, 503000, 4090000), tile, "IGN", "m")
        with patch.object(survey, "fetch") as fetch:
            result = survey.first_height(self.root, grid, mask, quiet)
            fetch.assert_not_called()
        np.testing.assert_equal(result, [[9, NODATA, NODATA], [4, NODATA, NODATA]])

    def test_chm_reader_loads_only_requested_tiles_and_reuses_clipped_values(self):
        grid = {"bounds": (101270, 4289980, 101290, 4290000)}
        mask = np.array([[True, True], [False, True]])
        tiles = np.ones((2, 128, 128), "<f4") * 7
        tiles[1, 0, 0] = 2
        tiles[1, 1, 0] = -999
        with patch.object(survey, "_chm_index", return_value=[1000]) as index, \
                patch.object(survey, "_range", return_value=tiles.tobytes()) as read:
            result = survey.second_height(self.root, grid, mask, quiet)
            np.testing.assert_equal(result, [[7, 2], [NODATA, NODATA]])
            np.testing.assert_equal(survey.second_height(self.root, grid, mask, quiet), result)
            index.assert_called_once()
            read.assert_called_once_with(crops.CHM, 1000, 1000 + tiles.nbytes)

    def test_separated_sites_do_not_request_the_intervening_landscape(self):
        grid = {"bounds": (100000, 4289990, 103840, 4290000)}
        mask = np.zeros((1, 384), dtype=bool)
        mask[0, [0, -1]] = True
        data = np.ones((128, 128), "<f4")
        with patch.object(survey, "_chm_index", return_value=[100, 200, 300]), \
                patch.object(survey, "_range", return_value=data.tobytes()) as read:
            result = survey.second_height(self.root, grid, mask, quiet)
            self.assertCountEqual([c.args[1] for c in read.call_args_list], [100, 300])
            self.assertEqual(np.count_nonzero(result == 1), 2)
            self.assertTrue(np.all(result[~mask] == NODATA))

    def test_return_year_matched_aerial_image_never_replace_blank_by_current(self):
        manifest = {"boundary": {"type": "Polygon", "coordinates": [
            [[-3, 36.8], [-2.5, 36.8], [-2.5, 37], [-3, 37], [-3, 36.8]]]}}
        image = Image.new("RGBA", (480, 480), (0, 0, 0, 0))
        data = BytesIO()
        image.save(data, format="PNG")
        with patch.object(survey, "read_manifest", return_value=manifest), \
                patch.object(survey, "fetch", return_value=data.getvalue()) as fetch:
            for args in ((-2.7, 36.9, 2017), (-3.5, 36.9, 2019)):
                with self.assertRaises(ValueError):
                    structure.load_sample(self.root, *args)
            fetch.assert_not_called()
            args = (-2.7, 36.9, 2019)
            with self.assertRaisesRegex(ValueError, "No 2019"):
                structure.load_sample(self.root, *args)
            self.assertEqual(fetch.call_args.args[1]["LAYERS"], "PNOA2019")
            image.putpixel((240, 240), (20, 91, 42, 255))
            data = BytesIO()
            image.save(data, format="PNG")
            fetch.return_value = data.getvalue()
            result, year = structure.load_sample(self.root, *args)
            self.assertEqual(year, 2019)
            self.assertTrue(result.startswith(b"\xff\xd8"))
            self.assertEqual(structure.load_sample(self.root, *args), (result, year))
            self.assertEqual(fetch.call_count, 2)

    def test_frame_coverage_and_period_only_include_supported_study_cells(self):
        grid = {"bounds": (500000, 4089980, 500020, 4090000), "mask": np.array([[True, True], [False, False]])}
        writer = MagicMock()
        writer.asset.return_value = None
        values = np.array([[5, np.nan], [8, 8]])
        with patch.object(structure, "pack_raster", return_value={"asset": "a"}) as pack:
            frame = structure._frame(writer, {"bounds": []}, grid, "height", values, 2014,
                                     "Height", "m", structure.HEIGHT, "PNOA", "Dec 2014 to Jan 2015",
                                     "2014-12-31", ("2014-12-01", "2015-01-31"))
            self.assertEqual(frame["coverage"], 50)
            self.assertEqual(frame["periodEnd"], "2015-01-31")
            loaded = pack.call_args.args[2].ReadAsArray()
            np.testing.assert_equal(loaded, [[5, NODATA], [NODATA, NODATA]])


if __name__ == "__main__":
    unittest.main()
