"""Verify moisture probes against small, published 20 m Sentinel-2 rasters."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from osgeo import gdal
    from pyproj import Transformer
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import ArchiveWriter, write_record
import eco_pixels
from geodata import ANALYSIS_CRS, NODATA, keep_values, make_raster
import regional_pixels
from regional_ndvi import FOLDER
import regional_runtime

CODE, OTHER = regional_runtime.PILOT
KEY = regional_runtime.selection_key([CODE])
DAY = "2021-08-03"
ASSET = f"rg-{KEY}-ndmi-{DAY}"
TO_WORLD = Transformer.from_crs(ANALYSIS_CRS, 4326, always_xy=True)


def point(x, y=10):
    lon, lat = TO_WORLD.transform(540000+x, 4080000-y)
    return dict(lon=lon, lat=lat)


def polygon(left, right):
    ring = [list(point(x, y).values()) for x, y in (
        (left, 0), (right, 0), (right, 40), (left, 40), (left, 0))]
    return dict(type="Polygon", coordinates=[ring])


def publish(path, left, layer, value, *, extension=False):
    asset = layer + ("-extra" if extension else "-original")
    bounds = [540000+left, 4079960, 540040+left, 4080000]
    samples = np.array([[value, NODATA], [0., .12]], dtype=np.float32)
    with ArchiveWriter(path) as writer:
        raster = make_raster(bounds, samples, names=[layer.upper()], units=["dimensionless"])
        frame = dict(asset=asset, captured=DAY, values=keep_values(path, asset, raster))
        with writer.write_asset(asset, {}, allow_empty=True):
            pass
        writer.publish(dict(title="Fixture", boundary=polygon(left, left+40), revision="fixture",
                            bounds=list(TO_WORLD.transform_bounds(*bounds)), coverage=[[DAY, DAY]],
                            regionalKey="grid" if extension else None, base=layer,
                            layers=[dict(id=layer, frames=[frame])], start=DAY, end=DAY))
    return path, asset


class RegionalNDMIPixels(unittest.TestCase):
    def setUp(self):
        gdal.UseExceptions()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.work = self.root / FOLDER / CODE / "mainland"
        self.original = publish(self.root / "andarax.sqlite", 0, "ndmi", .23)
        self.extension = publish(self.work / "regional-ndmi.sqlite", 40, "ndmi", -.35, extension=True)
        write_record(self.work.parent / "blocks.json", {"blocks": {"mainland": "grid"}})
        write_record(self.root / "regional/municipalities.geojson", {"features": [
            {"properties": {"id": CODE}, "geometry": polygon(0, 80)},
            {"properties": {"id": OTHER}, "geometry": polygon(80, 120)},
        ]})
        # Exercise the real pixel reader without launching a viewer or a GIS worker.
        self.enterContext(patch.object(regional_pixels, "_single", eco_pixels._inspect))
        self.enterContext(patch.object(eco_pixels, "_single", eco_pixels._inspect))
        self.enterContext(patch.object(eco_pixels, "_many", lambda *args: eco_pixels._inspect_many(*args)["readings"]))

    def test_exact_native_values_for_both_sides_and_batched_probes(self):
        # The supplementary greenness archive can cover the same date and location.
        publish(self.root / regional_pixels.EXTRA, 40, "ndvi", .99)
        body = dict(asset=ASSET, layer="ndmi", captured=DAY, mode="ndmi")
        for x, expected in [(10, .23), (50, -.35)]:
            reading = eco_pixels.block(self.root, {**body, **point(x)})
            self.assertEqual(reading["values"], [expected])
            self.assertEqual(reading["mode"], "ndmi")
            self.assertEqual((reading["layer"], reading["unit"], reading["captured"]), ("ndmi", "NDMI", DAY))
            self.assertEqual((reading["resolution"], reading["resolutionUnit"]), (20, "m"))
        points = [point(50), point(10), point(50, 30), point(70), point(90)]
        rows = eco_pixels.block(self.root, dict(body, points=points))["readings"]
        self.assertEqual([r.get("values") for r in rows], [[-.35], [.23], [0.], [None], None])
        self.assertEqual([r.get("evidence") for r in rows], [[1], [1], [1], [0], None])
        self.assertTrue(all(r["mode"] == "ndmi" for r in rows))
        self.assertFalse(rows[-1]["available"])

    def test_missing_day_unselected_town_and_outdated_grid_never_fall_back_to_ndvi(self):
        publish(self.root / regional_pixels.EXTRA, 40, "ndvi", .99)
        for asset in (ASSET.replace(DAY, "2021-08-04"), f"rg-{regional_runtime.selection_key([OTHER])}-ndmi-{DAY}"):
            self.assertFalse(eco_pixels.block(self.root, dict(asset=asset, **point(50)))["available"])
        write_record(self.work.parent / "blocks.json", {"blocks": {"mainland": "new-grid"}})
        self.assertFalse(eco_pixels.block(self.root, dict(asset=ASSET, **point(50)))["available"])

    def test_mosaic_revision_and_frame_identity(self):
        body = dict(asset=ASSET, mode="ndvi", regionalRevision="shown", **point(50))
        entries = {ASSET: [self.original, self.extension]}
        with patch.dict(regional_runtime._mosaics, {(self.root, "shown"): (entries, {})}):
            self.assertEqual(eco_pixels.block(self.root, body)["values"], [-.35])
            entries[ASSET] = [self.original, (self.extension[0], "replaced-asset")]
            self.assertFalse(eco_pixels.block(self.root, body)["available"])
            for bad in (dict(layer="ndvi"), dict(captured="2021-08-05"), dict(regionalRevision="expired")):
                with self.assertRaises(ValueError):
                    eco_pixels.block(self.root, {**body, **bad})
