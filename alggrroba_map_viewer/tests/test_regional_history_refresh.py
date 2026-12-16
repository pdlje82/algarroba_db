"""Small offline historical input checks. Never contact an imagery provider."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from archive import read_record, write_record
import historical_tree_sources as sources
import regional_history_refresh as refresh

try:
    import numpy as np
    import historical_tree_epochs as epochs
    from eco_structure_crops import save_tif
    from geodata import rectangle, transform_geometry
except ImportError as error:
    raise unittest.SkipTest("QGIS Python is required.") from error


class HistoryRefresh(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        b = self.bounds = (500010, 4099800, 501210, 4100400)
        boundary = json.loads(transform_geometry(rectangle((b[0]+1, b[1]+1, b[2]-1, b[3]-1)), 25830, 4326).ExportToJson())
        self.folder = self.root / sources.FOLDER
        self.folder.mkdir(parents=True)
        write_record(self.root / "regional/municipalities.geojson",
                     {"features": [dict(geometry=boundary, properties=dict(proposed=True))]})
        self.space = self.enterContext(patch("regional_jobs.space", return_value=dict(used=10, limit=10**11, blocked=None)))
        self.online = self.enterContext(patch.object(sources, "urlopen", side_effect=OSError("https://secret.test/token")))
        self.glad = self.enterContext(patch.object(epochs, "_glad_window", side_effect=OSError("network")))
        self.nasa = self.enterContext(patch.object(epochs, "fetch", side_effect=OSError("network")))
        self.progress = Mock()
        self.enterContext(patch.object(sources, "GLAD_YEARS", (2008,)))
        self.enterContext(patch.object(sources, "GPW_YEARS", (2008,)))
        self.enterContext(patch.object(epochs, "glad", wraps=lambda root, progress: self._glad(root, progress, (2008,))))
        self.record = dict(state="complete", done=1, total=1, inputs={"csic-height-2008.tif": dict(valid=750)})
        write_record(self.folder / "csic.json", self.record)
        for key in ["csic-height-2008", "gpw-2008", "glad-2008", "gfcc-2010", "gfcc-dated-2009", "gfcc-2015"]:
            self.save(key)
        for y in sources.GFCC_YEARS:
            write_record(self.folder / f"gfcc-{y}.json", dict(datedYears=[2009] if y == 2010 else [], coverage=95))

    _glad = staticmethod(epochs.glad)

    def save(self, key):
        save_tif(self.folder / f"{key}.tif", self.bounds, np.ones((20, 40), np.float32), key, "m")

    def catalogue(self):
        item = dict(producto="sat", variable="H", region="61", anyo=2008, nodata=65535,
                    bandas=[dict(n=1, nombre="H", escala=.001, offset=0)], crs="EPSG:32630",
                    res_m=30, fichero="ForVar_Sat/CCAA_61_H_XGB_2008.cog")
        self.online.side_effect = lambda *a, **k: io.BytesIO(json.dumps(dict(capas=[item])).encode())

    def test_preview_offline_and_blocks_before_download(self):
        plan = refresh.preview(self.root)
        self.space.assert_called_once_with(self.root, plan["retainedBytes"] + plan["workingBytes"])
        self.assertIn("0 reference periods", " ".join(plan["steps"]))
        self.space.return_value["blocked"] = "limit"
        with self.assertRaisesRegex(ValueError, "limit"):
            refresh.run(self.root, self.progress)
        self.online.assert_not_called()
        self.progress.assert_not_called()

    def test_complete_reuses_saved_files_and_stages_local_tiles(self):
        self.catalogue()
        with patch.object(epochs, "copernicus", wraps=epochs.copernicus) as local, \
                patch.object(sources, "crop") as crop, patch.object(epochs, "earthdata_token") as token:
            result = refresh.run(self.root, self.progress)
            local.assert_called_once()
            token.assert_not_called()
            crop.assert_not_called()
        self.assertEqual(result["state"], "complete", result)
        self.assertEqual(result["jobs"], ["historyInputs"])
        self.assertEqual(result["done"], result["total"])
        self.assertEqual(read_record(self.folder / "csic.json")["inputs"], self.record["inputs"])
        self.assertNotIn(str(self.root), str(self.progress.call_args_list))
        self.glad.assert_not_called()
        self.nasa.assert_not_called()

    def test_imports_staged_tree_cover_without_remote_access(self):
        from geodata import make_raster
        from osgeo import gdal

        self.catalogue()
        shape = transform_geometry(rectangle(self.bounds), 25830, 3035)
        x, y = [round(a/20)*20 for a in shape.Centroid().GetPoint()[:2]]
        tile = self.root / epochs.STRUCTURE / "copernicus/history/TCD_2012_020m_E30N10_03035_V3_0.tif"
        tile.parent.mkdir(parents=True)
        with make_raster((x-1000, y-1000, x+1000, y+1000), np.full((100, 100), 75, np.uint8),
                         epsg=3035, nodata=255) as ds:
            with gdal.Translate(str(tile), ds, format="GTiff"):
                pass
        result = refresh.run(self.root, self.progress)
        self.assertEqual(result["state"], "complete", result)
        self.assertTrue((self.folder / "clms-2012.tif").is_file())
        self.nasa.assert_not_called()
        self.glad.assert_not_called()

    def test_downloads_only_missing_crop_then_reuses_it(self):
        self.catalogue()
        (self.folder / "csic-height-2008.tif").unlink()
        def crop(path, bounds, mask, item):
            self.save(path.stem)
            return int(mask.sum())
        with patch.object(sources, "crop", side_effect=crop) as request:
            self.assertEqual(refresh.run(self.root, self.progress)["state"], "complete")
            self.assertEqual(refresh.run(self.root, self.progress)["state"], "complete")
            request.assert_called_once()

    def test_failed_catalogue_keeps_good_local_inventory_and_checks_remaining_sources(self):
        before = (self.folder / "csic.json").read_bytes()
        result = refresh.run(self.root, self.progress)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(len(result["historyIssues"]), 1, result)
        self.assertIn("CSIC", result["historyIssues"][0])
        self.assertNotIn("secret", str(result) + str(self.progress.call_args_list))
        self.assertEqual(before, (self.folder / "csic.json").read_bytes())
        self.nasa.assert_not_called()

    def test_missing_dated_epoch_requires_nasa_and_saved_maps_are_checked(self):
        self.catalogue()
        (self.folder / "gfcc-dated-2009.tif").unlink()
        (self.folder / "glad-2008.tif").write_bytes(b"truncated")
        self.assertIn("1 reference periods", " ".join(refresh.preview(self.root)["steps"]))
        result = refresh.run(self.root, self.progress)
        self.nasa.assert_called_once()
        self.assertEqual(result["state"], "partial")
        self.assertEqual(len(result["historyIssues"]), 2, result)
        self.assertIn("GLAD", result["historyIssues"][0])
        self.assertIn("NASA", result["historyIssues"][1])

    def test_repeat_space_check_during_refresh_stops_on_low_space(self):
        self.space.side_effect = [self.space.return_value, dict(blocked="Storage full")]
        with patch.object(refresh, "monotonic", side_effect=[0, 31]), self.assertRaisesRegex(ValueError, "Storage full"):
            refresh.run(self.root, self.progress)
        self.online.assert_not_called()


if __name__ == "__main__":
    unittest.main()
